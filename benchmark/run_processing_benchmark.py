"""Measure platform processing timings for Adult Census and ACSIncome."""

import argparse
import hashlib
import json
import logging
import os
import sqlite3
import subprocess
import time
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd

DATA_DIR = Path(__file__).resolve().parent / "data"
RESULTS_DIR = Path(__file__).resolve().parent / "results"
REPO_ROOT = Path(__file__).resolve().parent.parent
TARGET_COLUMN = "income_label"
PROCESSING_FORMATS = ("csv", "json", "xlsx", "sqlite")
MECHANISMS = (
    {"name": "laplace", "endpoint": "differential-privacy", "epsilon": 1.0},
    {"name": "gauss", "endpoint": "df-gauss", "epsilon": 1.0, "delta": 1e-5},
)
ACS_CATEGORICAL_COLUMNS = {"COW", "SCHL", "MAR", "OCCP", "POBP", "RELP", "RAC1P", "SEX"}
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DatasetSpec:
    name: str
    path: Path


class BenchmarkApi:
    def __init__(self, base_url: str, token: str, poll_interval: float, timeout: float):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.client = httpx.Client(base_url=base_url.rstrip("/"), headers=headers, timeout=timeout)
        self.poll_interval = poll_interval
        self.timeout = timeout

    def close(self) -> None:
        self.client.close()

    @classmethod
    def login(cls, base_url: str, email: str, password: str, poll_interval: float, timeout: float) -> "BenchmarkApi":
        api = cls(base_url, "", poll_interval, timeout)
        try:
            response = api.client.post("auth/login", json={"email": email, "password": password})
            response.raise_for_status()
            api.client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"
            return api
        except httpx.HTTPError:
            api.close()
            raise

    def create_dataset(self, title: str) -> int:
        response = self.client.post(
            "datasets/",
            json={
                "title": title,
                "abstract": "Dataset created by the processing benchmark.",
                "description": "Automated processing benchmark dataset.",
                "keywords": ["benchmark", "anonymization", "processing"],
                "owners": [{"first_name": "Benchmark", "last_name": "Runner"}],
            },
        )
        response.raise_for_status()
        return response.json()["id"]

    def anonymize(self, dataset_id: int, path: Path, columns: list[str], mechanism: dict[str, Any]) -> str:
        data = {"columns": ",".join(columns), "epsilon": str(mechanism["epsilon"])}
        if "delta" in mechanism:
            data["delta"] = str(mechanism["delta"])
        with path.open("rb") as source:
            response = self.client.post(
                f"anonymization/{dataset_id}/{mechanism['endpoint']}",
                data=data,
                files={"file": (path.name, source, media_type(path))},
            )
        response.raise_for_status()
        return response.json()["task_id"]

    def wait_for_task(self, task_id: str, label: str) -> dict[str, Any]:
        deadline = time.monotonic() + self.timeout
        last_status = None
        last_report = 0.0
        while time.monotonic() < deadline:
            response = self.client.get(f"tasks/{task_id}")
            response.raise_for_status()
            task = response.json()
            now = time.monotonic()
            if task["status"] != last_status or now - last_report >= 30:
                logger.info("%s: %s", label, task["status"])
                last_status = task["status"]
                last_report = now
            if task["status"] in {"SUCCESS", "FAILURE"}:
                if task["status"] == "FAILURE":
                    raise RuntimeError(f"Task {task_id} failed: {task.get('result') or task.get('meta_data')}")
                return task
            time.sleep(self.poll_interval)
        raise TimeoutError(f"Task {task_id} did not finish within {self.timeout} seconds.")

    def download(self, dataset_id: int, output_format: str, label: str) -> tuple[bytes, dict[str, Any]]:
        response = self.client.get(f"datasets/{dataset_id}/download", params={"format": output_format})
        response.raise_for_status()
        task_id = response.headers.get("X-Download-Job-Id")
        if not task_id:
            raise RuntimeError("Download response did not include X-Download-Job-Id.")
        task = self.wait_for_task(task_id, label)
        return response.content, {"task_id": task_id, "timing": task.get("timing")}


def media_type(path: Path) -> str:
    return {
        ".csv": "text/csv",
        ".json": "application/json",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".sqlite": "application/x-sqlite3",
    }.get(path.suffix.lower(), "application/octet-stream")


def default_adult_path() -> Path:
    return DATA_DIR / "adult" / "adult.csv"


def default_acs_path() -> Path:
    return DATA_DIR / "acsincome" / "one_million_line" / "acs_income.csv"


def start_services() -> None:
    subprocess.run(["docker", "compose", "up", "-d"], cwd=REPO_ROOT, check=True)


def stop_services() -> None:
    subprocess.run(["docker", "compose", "down"], cwd=REPO_ROOT, check=True)


def wait_for_api(base_url: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    health_url = f"{base_url.rstrip('/')}/health/ping"
    logger.info("Waiting for API health check: %s", health_url)
    while time.monotonic() < deadline:
        try:
            if httpx.get(health_url, timeout=5.0).is_success:
                logger.info("API is ready.")
                return
        except httpx.HTTPError:
            pass
        time.sleep(1)
    raise TimeoutError(f"API did not become healthy within {timeout} seconds: {health_url}")


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load_adult(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    frame.columns = [str(column).strip() for column in frame.columns]
    target = next((column for column in frame.columns if column.lower() in {"income", TARGET_COLUMN}), None)
    if target is None:
        raise ValueError("Adult dataset must contain an income target column.")
    frame = frame.replace(r"^\s*\?\s*$", np.nan, regex=True)
    for column in frame.select_dtypes(include=["object", "string"]):
        frame[column] = frame[column].str.strip()
    frame[TARGET_COLUMN] = frame[target].astype(str).str.contains(">50K", regex=False).astype(int)
    return frame.drop(columns=[target]) if target != TARGET_COLUMN else frame


def load_acs_income(path: Path) -> pd.DataFrame:
    frame = pd.read_csv(path)
    if TARGET_COLUMN not in frame:
        raise ValueError(f"ACSIncome dataset must contain '{TARGET_COLUMN}'. Run benchmark/scripts/main.py first.")
    for column in ACS_CATEGORICAL_COLUMNS.intersection(frame.columns):
        frame[column] = frame[column].astype("string")
    return frame


def limit_rows(frame: pd.DataFrame, max_rows: int | None) -> pd.DataFrame:
    if max_rows is None or len(frame) <= max_rows:
        return frame.reset_index(drop=True)
    return frame.sample(n=max_rows, random_state=0).reset_index(drop=True)


def write_frame(frame: pd.DataFrame, path: Path, output_format: str) -> None:
    if output_format == "csv":
        frame.to_csv(path, index=False)
    elif output_format == "json":
        frame.to_json(path, orient="records")
    elif output_format == "xlsx":
        frame.to_excel(path, index=False)
    elif output_format == "sqlite":
        connection = sqlite3.connect(path)
        try:
            frame.to_sql("benchmark_data", connection, index=False, if_exists="replace")
        finally:
            connection.close()
    else:
        raise ValueError(f"Unsupported format: {output_format}")


def run_processing(api: BenchmarkApi, spec: DatasetSpec, frame: pd.DataFrame, work_dir: Path) -> list[dict[str, Any]]:
    results = []
    artifacts_dir = work_dir / "anonymized"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    for output_format in PROCESSING_FORMATS:
        path = work_dir / f"{spec.name}.{output_format}"
        logger.info("Preparing %s input as %s.", spec.name, output_format)
        write_frame(frame, path, output_format)
        for mechanism in MECHANISMS:
            label = f"{spec.name} | {output_format} | {mechanism['name']}"
            record = {
                "dataset": spec.name,
                "format": output_format,
                "mechanism": mechanism["name"],
                "epsilon": mechanism["epsilon"],
                "delta": mechanism.get("delta"),
                "file_size_bytes": path.stat().st_size,
                "selected_columns": list(frame.columns),
            }
            try:
                logger.info("Submitting %s.", label)
                dataset_id = api.create_dataset(f"Processing {spec.name} {output_format} {mechanism['name']}")
                task_id = api.anonymize(dataset_id, path, list(frame.columns), mechanism)
                task = api.wait_for_task(task_id, f"Anonymization ({label})")
                logger.info("Downloading %s.", label)
                content, download = api.download(dataset_id, output_format, f"Download ({label})")
                artifact_path = artifacts_dir / f"{spec.name}_{mechanism['name']}.{output_format}"
                artifact_path.write_bytes(content)
                logger.info("Saved %s.", artifact_path)
                results.append(
                    {
                        **record,
                        "dataset_id": dataset_id,
                        "task_id": task_id,
                        "timing": task.get("timing"),
                        "download": {**download, "bytes_downloaded": len(content)},
                        "anonymized_artifact_path": str(artifact_path),
                    }
                )
            except (httpx.HTTPError, RuntimeError, TimeoutError) as error:
                logger.error("%s failed: %s", label, error)
                results.append({**record, "error": f"{type(error).__name__}: {error}"})
    return results


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://localhost:8000/api/v1")
    parser.add_argument("--token", default=os.getenv("BENCHMARK_API_TOKEN"))
    parser.add_argument("--email", default=os.getenv("BENCHMARK_API_EMAIL", "client@client.com"))
    parser.add_argument("--password", default=os.getenv("BENCHMARK_API_PASSWORD", "client"))
    parser.add_argument("--start-services", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--adult-path", type=Path, default=default_adult_path())
    parser.add_argument("--acs-path", type=Path, default=default_acs_path())
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--max-rows", type=int)
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    specs = [DatasetSpec("adult", args.adult_path), DatasetSpec("acs_income", args.acs_path)]
    for spec in specs:
        if not spec.path.exists():
            raise SystemExit(f"Dataset not found: {spec.path}. Run benchmark/scripts/main.py first.")

    logger.info("Loading benchmark datasets...")
    frames = {
        "adult": limit_rows(load_adult(args.adult_path), args.max_rows),
        "acs_income": limit_rows(load_acs_income(args.acs_path), args.max_rows),
    }
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    work_dir = RESULTS_DIR / "work" / run_id
    work_dir.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {
        "run_id": run_id,
        "started_at": datetime.now(UTC).isoformat(),
        "configuration": {
            "api_url": args.api_url,
            "mechanisms": MECHANISMS,
            "formats": list(PROCESSING_FORMATS),
            "max_rows": args.max_rows,
            "services_started_by_script": args.start_services,
        },
        "datasets": [
            {**asdict(spec), "path": str(spec.path), "sha256": file_sha256(spec.path), "rows": len(frames[spec.name])}
            for spec in specs
        ],
        "processing": [],
    }
    if args.start_services:
        logger.info("Starting Docker Compose services...")
        start_services()
    wait_for_api(args.api_url, args.timeout)
    api = (
        BenchmarkApi(args.api_url, args.token, args.poll_interval, args.timeout)
        if args.token
        else BenchmarkApi.login(args.api_url, args.email, args.password, args.poll_interval, args.timeout)
    )
    try:
        for spec in specs:
            result["processing"].extend(run_processing(api, spec, frames[spec.name], work_dir))
    finally:
        api.close()
    result["finished_at"] = datetime.now(UTC).isoformat()
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    output = args.output or RESULTS_DIR / f"processing_benchmark_{run_id}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    logger.info("Processing benchmark results: %s", output)
    expected_records = len(specs) * len(PROCESSING_FORMATS) * len(MECHANISMS)
    completed_successfully = len(result["processing"]) == expected_records and not any(
        "error" in record for record in result["processing"]
    )
    if completed_successfully:
        if args.start_services:
            logger.info("Stopping Docker Compose services...")
            stop_services()
        logger.info("Processing benchmark completed successfully: %d artifacts generated.", expected_records)
    else:
        logger.error("Processing benchmark finished with failures. Docker Compose services remain available.")


if __name__ == "__main__":
    main()
