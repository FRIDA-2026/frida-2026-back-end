"""Run ML-quality and platform-processing experiments for Adult and ACSIncome."""

import argparse
import hashlib
import io
import json
import logging
import os
import sqlite3
import subprocess
import time
import zipfile
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import AdaBoostClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LinearRegression
from sklearn.metrics import (
    accuracy_score,
    cohen_kappa_score,
    f1_score,
    matthews_corrcoef,
    precision_score,
    recall_score,
)
from sklearn.model_selection import train_test_split
from sklearn.naive_bayes import GaussianNB
from sklearn.neighbors import KNeighborsClassifier
from sklearn.neural_network import MLPClassifier
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

DATA_DIR = Path(__file__).resolve().parent / "data"
RESULTS_DIR = Path(__file__).resolve().parent / "results"
REPO_ROOT = Path(__file__).resolve().parent.parent
TARGET_COLUMN = "income_label"
ROW_ID_COLUMN = "benchmark_row_id"
EPSILONS = (0.1, 0.5, 1.0, 5.0)
PROCESSING_FORMATS = ("csv", "json", "xlsx", "sqlite")
ACS_CATEGORICAL_COLUMNS = {"COW", "SCHL", "MAR", "OCCP", "POBP", "RELP", "RAC1P", "SEX"}


@dataclass(frozen=True)
class DatasetSpec:
    name: str
    path: Path


class BenchmarkApi:
    def __init__(self, base_url: str, token: str, poll_interval: float, timeout: float):
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self.client = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers=headers,
            timeout=timeout,
        )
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
        except Exception:
            api.close()
            raise

    def create_dataset(self, title: str) -> int:
        response = self.client.post(
            "datasets/",
            json={
                "title": title,
                "abstract": "Dataset created by the benchmark runner.",
                "description": "Automated benchmark dataset.",
                "keywords": ["benchmark", "anonymization", "evaluation"],
                "owners": [{"first_name": "Benchmark", "last_name": "Runner"}],
            },
        )
        response.raise_for_status()
        return response.json()["id"]

    def anonymize(self, dataset_id: int, path: Path, columns: list[str], epsilon: float) -> str:
        with path.open("rb") as source:
            response = self.client.post(
                f"anonymization/{dataset_id}/differential-privacy",
                data={"columns": ",".join(columns), "epsilon": str(epsilon)},
                files={"file": (path.name, source, media_type(path))},
            )
        response.raise_for_status()
        return response.json()["task_id"]

    def wait_for_task(self, task_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            response = self.client.get(f"tasks/{task_id}")
            response.raise_for_status()
            task = response.json()
            if task["status"] in {"SUCCESS", "FAILURE"}:
                if task["status"] == "FAILURE":
                    raise RuntimeError(f"Task {task_id} failed: {task.get('result') or task.get('meta_data')}")
                return task
            time.sleep(self.poll_interval)
        raise TimeoutError(f"Task {task_id} did not finish within {self.timeout} seconds.")

    def download(self, dataset_id: int, output_format: str) -> tuple[bytes, dict[str, Any]]:
        response = self.client.get(f"datasets/{dataset_id}/download", params={"format": output_format})
        response.raise_for_status()
        download_task_id = response.headers.get("X-Download-Job-Id")
        if not download_task_id:
            raise RuntimeError("Download response did not include X-Download-Job-Id.")
        task = self.wait_for_task(download_task_id)
        return response.content, {"task_id": download_task_id, "timing": task.get("timing")}


def media_type(path: Path) -> str:
    return {
        ".csv": "text/csv",
        ".json": "application/json",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".sqlite": "application/x-sqlite3",
    }.get(path.suffix.lower(), "application/octet-stream")


def default_adult_path() -> Path:
    extracted = DATA_DIR / "adult" / "adult_data.csv"
    return extracted if extracted.exists() else DATA_DIR / "adult" / "adult.csv"


def start_services() -> None:
    subprocess.run(["docker", "compose", "up", "-d"], cwd=REPO_ROOT, check=True)


def wait_for_api(base_url: str, timeout: float) -> None:
    deadline = time.monotonic() + timeout
    health_url = f"{base_url.rstrip('/')}/health/ping"
    while time.monotonic() < deadline:
        try:
            response = httpx.get(health_url, timeout=5.0)
            if response.is_success:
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
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as archive:
            member = next((name for name in archive.namelist() if Path(name).name == "adult.csv"), None)
            if member is None:
                raise ValueError(f"Adult archive does not contain adult.csv: {path}")
            with archive.open(member) as source:
                frame = pd.read_csv(source)
    else:
        frame = pd.read_csv(path)
    frame.columns = [str(column).strip() for column in frame.columns]
    target = next((column for column in frame.columns if column.lower() in {"income", "income_label"}), None)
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


def feature_columns(frame: pd.DataFrame) -> list[str]:
    return [column for column in frame.columns if column not in {TARGET_COLUMN, ROW_ID_COLUMN}]


def make_preprocessor(frame: pd.DataFrame) -> ColumnTransformer:
    features = feature_columns(frame)
    numeric = [column for column in features if pd.api.types.is_numeric_dtype(frame[column])]
    categorical = [column for column in features if column not in numeric]
    return ColumnTransformer(
        [
            ("numeric", Pipeline([("impute", SimpleImputer(strategy="median")), ("scale", StandardScaler())]), numeric),
            (
                "categorical",
                Pipeline(
                    [
                        ("impute", SimpleImputer(strategy="most_frequent")),
                        ("encode", OneHotEncoder(handle_unknown="ignore", sparse_output=False)),
                    ]
                ),
                categorical,
            ),
        ],
        remainder="drop",
    )


def models(frame: pd.DataFrame, seed: int) -> dict[str, Pipeline]:
    def pipeline(model: Any) -> Pipeline:
        return Pipeline([("prepare", make_preprocessor(frame)), ("model", model)])

    return {
        "knn": pipeline(KNeighborsClassifier()),
        "gaussian_naive_bayes": pipeline(GaussianNB()),
        "random_forest": pipeline(RandomForestClassifier(n_estimators=100, random_state=seed, n_jobs=-1)),
        "linear_regression": pipeline(LinearRegression()),
        "multilayer_perceptron": pipeline(MLPClassifier(random_state=seed, max_iter=300)),
        "adaboost": pipeline(AdaBoostClassifier(random_state=seed)),
    }


def evaluate_models(train: pd.DataFrame, test: pd.DataFrame, seed: int) -> list[dict[str, Any]]:
    columns = feature_columns(train)
    results = []
    for name, model in models(train, seed).items():
        try:
            model.fit(train[columns], train[TARGET_COLUMN])
            prediction = model.predict(test[columns])
            if name == "linear_regression":
                prediction = (prediction >= 0.5).astype(int)
            results.append(
                {
                    "model": name,
                    "accuracy": accuracy_score(test[TARGET_COLUMN], prediction),
                    "f1_score": f1_score(test[TARGET_COLUMN], prediction, zero_division=0),
                    "cohen_kappa": cohen_kappa_score(test[TARGET_COLUMN], prediction),
                    "mcc": matthews_corrcoef(test[TARGET_COLUMN], prediction),
                    "precision": precision_score(test[TARGET_COLUMN], prediction, zero_division=0),
                    "recall": recall_score(test[TARGET_COLUMN], prediction, zero_division=0),
                }
            )
        except Exception as error:
            results.append({"model": name, "error": f"{type(error).__name__}: {error}"})
    return results


def write_frame(frame: pd.DataFrame, path: Path, output_format: str) -> None:
    if output_format == "csv":
        frame.to_csv(path, index=False)
    elif output_format == "json":
        frame.to_json(path, orient="records")
    elif output_format == "xlsx":
        frame.to_excel(path, index=False)
    elif output_format == "sqlite":
        with sqlite3.connect(path) as connection:
            frame.to_sql("benchmark_data", connection, index=False, if_exists="replace")
    else:
        raise ValueError(f"Unsupported format: {output_format}")


def anonymize_frame(
    api: BenchmarkApi, frame: pd.DataFrame, directory: Path, epsilon: float
) -> tuple[pd.DataFrame, dict[str, Any]]:
    directory.mkdir(parents=True, exist_ok=True)
    source = directory / "train.csv"
    frame.to_csv(source, index=False)
    dataset_id = api.create_dataset(f"ML benchmark epsilon {epsilon}")
    task_id = api.anonymize(dataset_id, source, feature_columns(frame), epsilon)
    task = api.wait_for_task(task_id)
    content, download_job = api.download(dataset_id, "csv")
    anonymized = pd.read_csv(io.BytesIO(content))
    expected = frame[[ROW_ID_COLUMN, TARGET_COLUMN]]
    anonymized = anonymized.merge(expected, on=ROW_ID_COLUMN, how="inner", suffixes=("", "_original"))
    if f"{TARGET_COLUMN}_original" in anonymized:
        anonymized[TARGET_COLUMN] = anonymized[f"{TARGET_COLUMN}_original"]
        anonymized = anonymized.drop(columns=[f"{TARGET_COLUMN}_original"])
    if len(anonymized) != len(frame):
        raise RuntimeError(f"Anonymized output has {len(anonymized)} rows; expected {len(frame)}.")
    anonymized = anonymized.sort_values(ROW_ID_COLUMN).reset_index(drop=True)
    return anonymized, {
        "dataset_id": dataset_id,
        "task_id": task_id,
        "timing": task.get("timing"),
        "download": download_job,
    }


def run_ml(
    api: BenchmarkApi, spec: DatasetSpec, frame: pd.DataFrame, repetitions: int, seed: int, work_dir: Path
) -> list[dict[str, Any]]:
    outcomes = []
    for repetition in range(repetitions):
        train, test = train_test_split(
            frame, test_size=0.2, random_state=seed + repetition, stratify=frame[TARGET_COLUMN]
        )
        train = train.reset_index(drop=True)
        test = test.reset_index(drop=True)
        train[ROW_ID_COLUMN] = np.arange(len(train))
        test[ROW_ID_COLUMN] = np.arange(len(test))
        outcomes.append(
            {
                "dataset": spec.name,
                "repetition": repetition,
                "variant": "baseline",
                "metrics": evaluate_models(train, test, seed + repetition),
            }
        )
        for epsilon in EPSILONS:
            try:
                anonymized, job = anonymize_frame(api, train, work_dir / f"{spec.name}_{repetition}_{epsilon}", epsilon)
                outcomes.append(
                    {
                        "dataset": spec.name,
                        "repetition": repetition,
                        "variant": "laplace",
                        "epsilon": epsilon,
                        "metrics": evaluate_models(anonymized, test, seed + repetition),
                        "job": job,
                    }
                )
            except Exception as error:
                outcomes.append(
                    {
                        "dataset": spec.name,
                        "repetition": repetition,
                        "variant": "laplace",
                        "epsilon": epsilon,
                        "error": f"{type(error).__name__}: {error}",
                    }
                )
    return outcomes


def run_processing(api: BenchmarkApi, spec: DatasetSpec, frame: pd.DataFrame, work_dir: Path) -> list[dict[str, Any]]:
    results = []
    for output_format in PROCESSING_FORMATS:
        path = work_dir / f"{spec.name}.{output_format}"
        write_frame(frame, path, output_format)
        try:
            dataset_id = api.create_dataset(f"Processing benchmark {spec.name} {output_format}")
            task_id = api.anonymize(dataset_id, path, feature_columns(frame), epsilon=1.0)
            task = api.wait_for_task(task_id)
            _content, download_job = api.download(dataset_id, output_format)
            results.append(
                {
                    "dataset": spec.name,
                    "format": output_format,
                    "epsilon": 1.0,
                    "file_size_bytes": path.stat().st_size,
                    "dataset_id": dataset_id,
                    "task_id": task_id,
                    "timing": task.get("timing"),
                    "download": download_job,
                }
            )
        except Exception as error:
            results.append(
                {
                    "dataset": spec.name,
                    "format": output_format,
                    "epsilon": 1.0,
                    "file_size_bytes": path.stat().st_size,
                    "error": f"{type(error).__name__}: {error}",
                }
            )
    return results


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://localhost:8000/api/v1")
    parser.add_argument("--token", default=os.getenv("BENCHMARK_API_TOKEN"))
    parser.add_argument("--email", default=os.getenv("BENCHMARK_API_EMAIL", "client@client.com"))
    parser.add_argument("--password", default=os.getenv("BENCHMARK_API_PASSWORD", "client"))
    parser.add_argument("--start-services", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--adult-path", type=Path, default=default_adult_path())
    parser.add_argument("--acs-path", type=Path, default=DATA_DIR / "acsincome" / "one_million_line" / "acs_income.csv")
    parser.add_argument("--repetitions", type=int, default=1)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--max-rows", type=int)
    parser.add_argument("--skip-ml", action="store_true")
    parser.add_argument("--skip-processing", action="store_true")
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.repetitions < 1:
        raise SystemExit("--repetitions must be at least 1.")
    specs = [DatasetSpec("adult", args.adult_path), DatasetSpec("acs_income", args.acs_path)]
    for spec in specs:
        if not spec.path.exists():
            raise SystemExit(f"Dataset not found: {spec.path}. Run benchmark/scripts/main.py first.")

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
            "epsilons": list(EPSILONS),
            "processing_epsilon": 1.0,
            "repetitions": args.repetitions,
            "seed": args.seed,
            "max_rows": args.max_rows,
            "services_started_by_script": args.start_services,
        },
        "datasets": [
            {
                **asdict(spec),
                "path": str(spec.path),
                "sha256": file_sha256(spec.path),
                "rows": len(frames[spec.name]),
                "columns": len(frames[spec.name].columns),
            }
            for spec in specs
        ],
        "machine_learning": [],
        "processing": [],
    }
    if args.start_services:
        logging.basicConfig(level=logging.INFO, format="%(message)s")
        logging.info("Starting Docker Compose services...")
        start_services()
    wait_for_api(args.api_url, args.timeout)
    api = (
        BenchmarkApi(args.api_url, args.token, args.poll_interval, args.timeout)
        if args.token
        else BenchmarkApi.login(args.api_url, args.email, args.password, args.poll_interval, args.timeout)
    )
    try:
        for spec in specs:
            if not args.skip_ml:
                result["machine_learning"].extend(
                    run_ml(api, spec, frames[spec.name], args.repetitions, args.seed, work_dir)
                )
            if not args.skip_processing:
                result["processing"].extend(run_processing(api, spec, frames[spec.name], work_dir))
    finally:
        api.close()
    result["finished_at"] = datetime.now(UTC).isoformat()
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    output = args.output or RESULTS_DIR / f"benchmark_{run_id}.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2, default=str) + "\n", encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    logging.info("Benchmark results: %s", output)


if __name__ == "__main__":
    main()
