"""Measure platform processing timings for Adult Census and ACSIncome."""

import argparse
import hashlib
import io
import json
import logging
import os
import sqlite3
import statistics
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
ML_EPSILONS = (0.1, 0.5, 1.0, 5.0)
PROCESSING_FORMATS = ("csv", "json", "xlsx", "sqlite")
MECHANISMS = (
    {"name": "laplace", "endpoint": "differential-privacy", "epsilon": 1.0},
    {"name": "gauss", "endpoint": "df-gauss", "epsilon": 1.0, "delta": 1e-5},
)
ACS_CATEGORICAL_COLUMNS = {"COW", "SCHL", "MAR", "OCCP", "POBP", "RELP", "RAC1P", "SEX"}
ML_CATEGORY_TOKEN_PREFIX = "__BENCHMARK_CATEGORY__"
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


def default_ml_acs_path() -> Path:
    return DATA_DIR / "acsincome" / "joined" / "California.csv"


def start_services(environment: dict[str, str], services: tuple[str, ...] | None = None) -> None:
    command = ["docker", "compose", "up", "-d", "--build"]
    if services:
        command.extend(services)
    subprocess.run(command, cwd=REPO_ROOT, check=True, env=environment)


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


def run_processing(
    api: BenchmarkApi,
    spec: DatasetSpec,
    frame: pd.DataFrame,
    work_dir: Path,
    repetition: int,
    warmup: bool,
    encryption_enabled: bool,
    formats: tuple[str, ...] = PROCESSING_FORMATS,
    mechanisms: tuple[dict[str, Any], ...] = MECHANISMS,
) -> list[dict[str, Any]]:
    results = []
    artifacts_dir = work_dir / f"repetition_{repetition:02d}" / "anonymized"
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    input_dir = work_dir / f"repetition_{repetition:02d}" / "inputs"
    input_dir.mkdir(parents=True, exist_ok=True)
    for output_format in formats:
        path = input_dir / f"{spec.name}.{output_format}"
        logger.info("Preparing %s input as %s.", spec.name, output_format)
        write_frame(frame, path, output_format)
        for mechanism in mechanisms:
            label = f"{spec.name} | {output_format} | {mechanism['name']}"
            record = {
                "dataset": spec.name,
                "format": output_format,
                "mechanism": mechanism["name"],
                "epsilon": mechanism["epsilon"],
                "delta": mechanism.get("delta"),
                "file_size_bytes": path.stat().st_size,
                "selected_columns": list(frame.columns),
                "repetition": repetition,
                "warmup": warmup,
                "encryption_enabled": encryption_enabled,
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


def numeric_summary(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"count": 0, "mean": None, "stddev": None}
    return {
        "count": len(values),
        "mean": round(statistics.fmean(values), 3),
        "stddev": round(statistics.stdev(values), 3) if len(values) > 1 else 0.0,
    }


def summarize_processing(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple, list[dict[str, Any]]] = {}
    for record in records:
        if record["warmup"]:
            continue
        key = (
            record["dataset"],
            record["format"],
            record["mechanism"],
            record["epsilon"],
            record["delta"],
            record["encryption_enabled"],
        )
        groups.setdefault(key, []).append(record)

    summaries = []
    for key, grouped_records in groups.items():
        successful = [record for record in grouped_records if "error" not in record]
        phase_values: dict[str, dict[str, list[float]]] = {}
        for record in successful:
            for phase_name, phase in record["timing"].get("phases", {}).items():
                measurements = phase_values.setdefault(phase_name, {"duration_ms": [], "rss_delta_bytes": []})
                measurements["duration_ms"].append(phase["duration_ms"])
                if phase.get("rss_delta_bytes") is not None:
                    measurements["rss_delta_bytes"].append(phase["rss_delta_bytes"])
        summaries.append(
            {
                "dataset": key[0],
                "format": key[1],
                "mechanism": key[2],
                "epsilon": key[3],
                "delta": key[4],
                "encryption_enabled": key[5],
                "failures": len(grouped_records) - len(successful),
                "job_duration_ms": numeric_summary([record["timing"]["duration_ms"] for record in successful]),
                "download_duration_ms": numeric_summary(
                    [record["download"]["timing"]["duration_ms"] for record in successful]
                ),
                "phases": {
                    name: {
                        "duration_ms": numeric_summary(values["duration_ms"]),
                        "rss_delta_bytes": numeric_summary(values["rss_delta_bytes"]),
                    }
                    for name, values in phase_values.items()
                },
            }
        )
    return summaries


def compose_environment(
    encryption_enabled: bool,
    eager: bool = False,
    worker_concurrency: int | None = None,
) -> dict[str, str]:
    environment = os.environ.copy()
    environment.update(
        {
            "BENCHMARK_MODE": "true",
            "BENCHMARK_DISABLE_UPLOAD_ENCRYPTION": str(not encryption_enabled).lower(),
            "CELERY_TASK_ALWAYS_EAGER": str(eager).lower(),
        }
    )
    if worker_concurrency is not None:
        environment.update(
            {
                "SMALL_WORKER_CONCURRENCY": str(worker_concurrency),
                "LARGE_WORKER_CONCURRENCY": str(worker_concurrency),
            }
        )
    return environment


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://localhost:8000/api/v1")
    parser.add_argument("--token", default=os.getenv("BENCHMARK_API_TOKEN"))
    parser.add_argument("--email", default=os.getenv("BENCHMARK_API_EMAIL", "client@client.com"))
    parser.add_argument("--password", default=os.getenv("BENCHMARK_API_PASSWORD", "client"))
    parser.add_argument("--start-services", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--adult-path", type=Path, default=default_adult_path())
    parser.add_argument("--acs-path", type=Path, default=default_acs_path())
    parser.add_argument(
        "--ml-acs-path",
        type=Path,
        default=default_ml_acs_path(),
        help="ACSIncome source used only when preparing ML datasets (default: California).",
    )
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--max-rows", type=int)
    parser.add_argument("--repetitions", type=int, default=5)
    parser.add_argument("--warmup-runs", type=int, default=1)
    parser.add_argument("--include-encryption-baseline", action="store_true")
    parser.add_argument("--prepare-ml-datasets", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def write_result(result: dict[str, Any], output: Path) -> None:
    result["summary"] = summarize_processing(result["processing"])
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")


def epsilon_slug(epsilon: float) -> str:
    return str(epsilon).replace(".", "_")


def ml_mechanisms() -> tuple[dict[str, Any], ...]:
    return tuple(
        mechanism
        for epsilon in ML_EPSILONS
        for mechanism in (
            {"name": "laplace", "endpoint": "differential-privacy", "epsilon": epsilon},
            {"name": "gauss", "endpoint": "df-gauss", "epsilon": epsilon, "delta": 1e-5},
        )
    )


def ml_column_types(spec: DatasetSpec, frame: pd.DataFrame) -> tuple[list[str], list[str]]:
    """Return the categorical and numerical feature columns used by the ML package."""
    feature_columns = [column for column in frame.columns if column != TARGET_COLUMN]
    if spec.name == "acs_income":
        categorical = sorted(ACS_CATEGORICAL_COLUMNS.intersection(feature_columns))
    else:
        categorical = [
            column
            for column in feature_columns
            if pd.api.types.is_object_dtype(frame[column].dtype) or pd.api.types.is_string_dtype(frame[column].dtype)
        ]
    numerical = [column for column in feature_columns if column not in categorical]
    return categorical, numerical


def encode_categories_for_anonymization(
    frame: pd.DataFrame, columns: list[str]
) -> tuple[pd.DataFrame, dict[str, dict[str, Any]]]:
    """Make numeric category codes unambiguously categorical for the API.

    CSV has no type metadata and the anonymization strategies intentionally
    parse numeric-looking strings as numbers. Tokens force randomised response
    without changing the API contract. The returned maps restore the original
    category values after the anonymized CSV is downloaded.
    """
    encoded = frame.copy()
    reverse_maps: dict[str, dict[str, Any]] = {}
    for column in columns:
        values = encoded[column].dropna().unique().tolist()
        forward = {
            value: f"{ML_CATEGORY_TOKEN_PREFIX}{column}__{index}"
            for index, value in enumerate(values)
        }
        reverse_maps[column] = {token: value for value, token in forward.items()}
        encoded[column] = encoded[column].map(forward).astype("string")
    return encoded, reverse_maps


def decode_anonymized_categories(content: bytes, reverse_maps: dict[str, dict[str, Any]]) -> pd.DataFrame:
    """Decode API output and reject categories outside the uploaded domain."""
    categorical_columns = list(reverse_maps)
    frame = pd.read_csv(io.BytesIO(content), dtype=dict.fromkeys(categorical_columns, "string"))
    for column, reverse in reverse_maps.items():
        observed = set(frame[column].dropna().tolist())
        unknown = observed.difference(reverse)
        if unknown:
            sample = sorted(str(value) for value in unknown)[:5]
            raise ValueError(f"Unexpected anonymized categories in '{column}': {sample}")
        frame[column] = frame[column].map(reverse).astype("string")
    return frame


def validate_ml_artifact(
    original: pd.DataFrame,
    anonymized: pd.DataFrame,
    categorical_columns: list[str],
) -> None:
    """Validate the invariants required by the downstream ML benchmark."""
    if list(anonymized.columns) != list(original.columns):
        raise ValueError("Anonymized ML artifact changed the dataset columns or their order.")
    if len(anonymized) != len(original):
        raise ValueError("Anonymized ML artifact changed the number of rows.")

    original_target = original[TARGET_COLUMN].astype("string").reset_index(drop=True)
    anonymized_target = anonymized[TARGET_COLUMN].astype("string").reset_index(drop=True)
    if not original_target.equals(anonymized_target):
        raise ValueError(f"Anonymized ML artifact changed the target column '{TARGET_COLUMN}'.")

    for column in categorical_columns:
        original_domain = set(original[column].dropna().astype("string"))
        anonymized_domain = set(anonymized[column].dropna().astype("string"))
        if not anonymized_domain.issubset(original_domain):
            unexpected = sorted(anonymized_domain.difference(original_domain))[:5]
            raise ValueError(f"Column '{column}' contains categories outside its original domain: {unexpected}")


def prepare_ml_datasets(
    args: argparse.Namespace,
    specs: list[DatasetSpec],
    frames: dict[str, pd.DataFrame],
    run_id: str,
) -> dict[str, Any]:
    output_dir = RESULTS_DIR / "ml_datasets" / run_id
    manifest: dict[str, Any] = {
        "output_dir": str(output_dir),
        "target_column": TARGET_COLUMN,
        "epsilons": list(ML_EPSILONS),
        "datasets": [],
    }

    if args.start_services:
        logger.info("Starting encrypted services to prepare machine-learning datasets.")
        stop_services()
        start_services(compose_environment(True))
    wait_for_api(args.api_url, args.timeout)
    api = (
        BenchmarkApi(args.api_url, args.token, args.poll_interval, args.timeout)
        if args.token
        else BenchmarkApi.login(args.api_url, args.email, args.password, args.poll_interval, args.timeout)
    )
    try:
        for spec in specs:
            frame = frames[spec.name]
            dataset_dir = output_dir / spec.name
            dataset_dir.mkdir(parents=True, exist_ok=True)
            original_path = dataset_dir / "original.csv"
            write_frame(frame, original_path, "csv")
            feature_columns = [column for column in frame.columns if column != TARGET_COLUMN]
            categorical_columns, numerical_columns = ml_column_types(spec, frame)

            # ACSIncome represents categories as numeric codes. The temporary
            # upload tokens make those codes categorical to the unchanged API;
            # downloaded artifacts are decoded before they enter the ML package.
            if spec.name == "acs_income":
                upload_frame, reverse_maps = encode_categories_for_anonymization(frame, categorical_columns)
                upload_path = dataset_dir / "_anonymization_input.csv"
                write_frame(upload_frame, upload_path, "csv")
            else:
                reverse_maps = {}
                upload_path = original_path

            dataset_entry: dict[str, Any] = {
                "name": spec.name,
                "rows": len(frame),
                "target_column": TARGET_COLUMN,
                "feature_columns": feature_columns,
                "categorical_columns": categorical_columns,
                "numerical_columns": numerical_columns,
                "original": {"path": str(original_path), "sha256": file_sha256(original_path)},
                "anonymized": [],
            }
            for mechanism in ml_mechanisms():
                label = f"ML {spec.name} | {mechanism['name']} | epsilon={mechanism['epsilon']}"
                artifact_path = dataset_dir / (f"{mechanism['name']}_epsilon_{epsilon_slug(mechanism['epsilon'])}.csv")
                artifact: dict[str, Any] = {
                    "mechanism": mechanism["name"],
                    "epsilon": mechanism["epsilon"],
                    "delta": mechanism.get("delta"),
                    "path": str(artifact_path),
                }
                try:
                    logger.info("Preparing %s.", label)
                    dataset_id = api.create_dataset(label)
                    task_id = api.anonymize(dataset_id, upload_path, feature_columns, mechanism)
                    task = api.wait_for_task(task_id, label)
                    content, download = api.download(dataset_id, "csv", f"Download ({label})")
                    if reverse_maps:
                        anonymized_frame = decode_anonymized_categories(content, reverse_maps)
                    else:
                        anonymized_frame = pd.read_csv(io.BytesIO(content))
                    validate_ml_artifact(frame, anonymized_frame, categorical_columns)
                    write_frame(anonymized_frame, artifact_path, "csv")
                    artifact.update(
                        {
                            "dataset_id": dataset_id,
                            "task_id": task_id,
                            "sha256": file_sha256(artifact_path),
                            "timing": task.get("timing"),
                            "download": download,
                        }
                    )
                except (httpx.HTTPError, RuntimeError, TimeoutError, ValueError) as error:
                    logger.error("%s failed: %s", label, error)
                    artifact["error"] = f"{type(error).__name__}: {error}"
                dataset_entry["anonymized"].append(artifact)
            if upload_path != original_path:
                upload_path.unlink(missing_ok=True)
            manifest["datasets"].append(dataset_entry)
    finally:
        api.close()

    successful = not any("error" in artifact for dataset in manifest["datasets"] for artifact in dataset["anonymized"])
    manifest["successful"] = successful
    manifest_path = output_dir / "manifest.json"
    manifest["manifest_path"] = str(manifest_path)
    manifest_path.write_text(json.dumps(manifest, indent=2, default=str) + "\n", encoding="utf-8")
    if successful and args.start_services:
        logger.info("Machine-learning datasets are ready. Stopping Docker Compose services...")
        stop_services()
    return manifest


def run_scenario(
    args: argparse.Namespace,
    specs: list[DatasetSpec],
    frames: dict[str, pd.DataFrame],
    work_dir: Path,
    result: dict[str, Any],
    output: Path,
    encryption_enabled: bool,
    formats: tuple[str, ...],
    mechanisms: tuple[dict[str, Any], ...],
) -> bool:
    if not args.start_services and not encryption_enabled:
        raise SystemExit("The plaintext baseline requires services started by this script.")

    if args.start_services:
        logger.info("Starting services with encryption_enabled=%s.", encryption_enabled)
        stop_services()
        start_services(compose_environment(encryption_enabled))
    wait_for_api(args.api_url, args.timeout)
    api = (
        BenchmarkApi(args.api_url, args.token, args.poll_interval, args.timeout)
        if args.token
        else BenchmarkApi.login(args.api_url, args.email, args.password, args.poll_interval, args.timeout)
    )
    try:
        for trial in range(1, args.warmup_runs + args.repetitions + 1):
            warmup = trial <= args.warmup_runs
            repetition = trial - args.warmup_runs if not warmup else -trial
            logger.info(
                "Running %s %s for encryption_enabled=%s.",
                "warm-up" if warmup else "repetition",
                trial if warmup else repetition,
                encryption_enabled,
            )
            for spec in specs:
                result["processing"].extend(
                    run_processing(
                        api,
                        spec,
                        frames[spec.name],
                        work_dir,
                        repetition,
                        warmup,
                        encryption_enabled,
                        formats,
                        mechanisms,
                    )
                )
            write_result(result, output)
    finally:
        api.close()

    scenario_records = [
        record
        for record in result["processing"]
        if record["encryption_enabled"] == encryption_enabled and not record["warmup"]
    ]
    successful = bool(scenario_records) and not any("error" in record for record in scenario_records)
    if successful and args.start_services:
        logger.info("Stopping Docker Compose services...")
        stop_services()
    return successful


def main() -> None:
    args = parse_args()
    if args.repetitions < 1 or args.warmup_runs < 0:
        raise SystemExit("--repetitions must be at least 1 and --warmup-runs cannot be negative.")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    processing_specs = [DatasetSpec("adult", args.adult_path), DatasetSpec("acs_income", args.acs_path)]
    for spec in processing_specs:
        if not spec.path.exists():
            raise SystemExit(f"Dataset not found: {spec.path}. Run benchmark/scripts/main.py first.")

    logger.info("Loading benchmark datasets...")
    frames = {
        "adult": limit_rows(load_adult(args.adult_path), args.max_rows),
        "acs_income": limit_rows(load_acs_income(args.acs_path), args.max_rows),
    }
    if args.prepare_ml_datasets:
        if not args.ml_acs_path.exists():
            raise SystemExit(
                f"ML ACSIncome dataset not found: {args.ml_acs_path}. Run benchmark/scripts/main.py first."
            )
        ml_specs = [DatasetSpec("adult", args.adult_path), DatasetSpec("acs_income", args.ml_acs_path)]
        ml_frames = {
            "adult": frames["adult"],
            "acs_income": limit_rows(load_acs_income(args.ml_acs_path), args.max_rows),
        }
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    work_dir = RESULTS_DIR / "work" / run_id
    work_dir.mkdir(parents=True, exist_ok=True)
    output = args.output or RESULTS_DIR / f"processing_benchmark_{run_id}.json"
    result: dict[str, Any] = {
        "run_id": run_id,
        "started_at": datetime.now(UTC).isoformat(),
        "configuration": {
            "api_url": args.api_url,
            "mechanisms": MECHANISMS,
            "formats": list(PROCESSING_FORMATS),
            "max_rows": args.max_rows,
            "repetitions": args.repetitions,
            "warmup_runs": args.warmup_runs,
            "encryption_baseline": args.include_encryption_baseline,
            "prepare_ml_datasets": args.prepare_ml_datasets,
            "ml_acs_path": str(args.ml_acs_path),
            "services_started_by_script": args.start_services,
        },
        "datasets": [
            {**asdict(spec), "path": str(spec.path), "sha256": file_sha256(spec.path), "rows": len(frames[spec.name])}
            for spec in processing_specs
        ],
        "processing": [],
    }
    normal_success = run_scenario(
        args, processing_specs, frames, work_dir, result, output, True, PROCESSING_FORMATS, MECHANISMS
    )
    if args.include_encryption_baseline and normal_success:
        run_scenario(args, processing_specs, frames, work_dir, result, output, False, ("csv",), (MECHANISMS[0],))

    if args.prepare_ml_datasets:
        result["ml_datasets"] = prepare_ml_datasets(args, ml_specs, ml_frames, run_id)

    result["finished_at"] = datetime.now(UTC).isoformat()
    write_result(result, output)
    processing_succeeded = all("error" not in record for record in result["processing"] if not record["warmup"])
    ml_succeeded = not args.prepare_ml_datasets or result["ml_datasets"]["successful"]
    if processing_succeeded and ml_succeeded:
        logger.info("Processing benchmark completed successfully. Results: %s", output)
    else:
        logger.error("Processing benchmark finished with failures. Results: %s", output)


if __name__ == "__main__":
    main()
