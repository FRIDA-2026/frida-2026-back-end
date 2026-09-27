"""Measure eager execution and Celery worker concurrency for the processing pipeline."""

import argparse
import json
import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from run_processing_benchmark import (
    RESULTS_DIR,
    BenchmarkApi,
    DatasetSpec,
    compose_environment,
    default_acs_path,
    default_adult_path,
    file_sha256,
    limit_rows,
    load_acs_income,
    load_adult,
    start_services,
    stop_services,
    wait_for_api,
    write_frame,
)

logger = logging.getLogger(__name__)

# A compact matrix that isolates dispatch mode and available worker slots.
SCENARIOS = (
    {"name": "eager_sequential", "eager": True, "workers": 0, "concurrent_jobs": 1},
    {"name": "celery_1_worker_sequential", "eager": False, "workers": 1, "concurrent_jobs": 1},
    {"name": "celery_1_worker_concurrent", "eager": False, "workers": 1, "concurrent_jobs": 4},
    {"name": "celery_2_workers_concurrent", "eager": False, "workers": 2, "concurrent_jobs": 4},
    {"name": "celery_4_workers_concurrent", "eager": False, "workers": 4, "concurrent_jobs": 4},
)
LAPLACE = {"name": "laplace", "endpoint": "differential-privacy", "epsilon": 1.0}


def numeric_summary(values: list[float]) -> dict[str, float | int | None]:
    if not values:
        return {"count": 0, "mean": None, "stddev": None}
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / (len(values) - 1) if len(values) > 1 else 0
    return {"count": len(values), "mean": round(mean, 3), "stddev": round(variance**0.5, 3)}


def run_job(
    api_url: str,
    token: str,
    poll_interval: float,
    timeout: float,
    input_path: Path,
    columns: list[str],
    title: str,
    gate: threading.Barrier,
) -> dict[str, Any]:
    api = BenchmarkApi(api_url, token, poll_interval, timeout)
    try:
        dataset_id = api.create_dataset(title)
        gate.wait(timeout=timeout)
        started = time.perf_counter()
        task_id = api.anonymize(dataset_id, input_path, columns, LAPLACE)
        task = api.wait_for_task(task_id, title)
        elapsed_ms = (time.perf_counter() - started) * 1000
        return {
            "dataset_id": dataset_id,
            "task_id": task_id,
            "client_duration_ms": round(elapsed_ms, 3),
            "timing": task.get("timing"),
        }
    finally:
        api.close()


def run_batch(
    args: argparse.Namespace,
    spec: DatasetSpec,
    input_path: Path,
    columns: list[str],
    scenario: dict[str, Any],
    repetition: int,
    warmup: bool,
    token: str,
) -> dict[str, Any]:
    job_count = scenario["concurrent_jobs"]
    gate = threading.Barrier(job_count)
    started = time.perf_counter()
    records: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=job_count) as executor:
        futures = [
            executor.submit(
                run_job,
                args.api_url,
                token,
                args.poll_interval,
                args.timeout,
                input_path,
                columns,
                f"Concurrency {spec.name} {scenario['name']} {repetition}-{index}",
                gate,
            )
            for index in range(1, job_count + 1)
        ]
        for future in as_completed(futures):
            records.append(future.result())
    wall_duration_ms = (time.perf_counter() - started) * 1000
    return {
        "dataset": spec.name,
        "scenario": scenario["name"],
        "execution_mode": "eager" if scenario["eager"] else "celery",
        "worker_concurrency": scenario["workers"],
        "concurrent_jobs": job_count,
        "repetition": repetition,
        "warmup": warmup,
        "wall_duration_ms": round(wall_duration_ms, 3),
        "jobs": records,
    }


def summarize(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for record in records:
        if not record["warmup"]:
            groups.setdefault((record["dataset"], record["scenario"]), []).append(record)

    summaries = []
    for (_, _), grouped in groups.items():
        jobs = [job for record in grouped for job in record["jobs"]]
        summaries.append(
            {
                "dataset": grouped[0]["dataset"],
                "scenario": grouped[0]["scenario"],
                "execution_mode": grouped[0]["execution_mode"],
                "worker_concurrency": grouped[0]["worker_concurrency"],
                "concurrent_jobs": grouped[0]["concurrent_jobs"],
                "batches": len(grouped),
                "batch_wall_duration_ms": numeric_summary([record["wall_duration_ms"] for record in grouped]),
                "job_client_duration_ms": numeric_summary([job["client_duration_ms"] for job in jobs]),
                "job_pipeline_duration_ms": numeric_summary([job["timing"]["duration_ms"] for job in jobs]),
                "queue_wait_ms": numeric_summary(
                    [job["timing"].get("phases", {}).get("queue_wait", {}).get("duration_ms", 0.0) for job in jobs]
                ),
            }
        )
    return summaries


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://localhost:8000/api/v1")
    parser.add_argument("--token")
    parser.add_argument("--email", default="client@client.com")
    parser.add_argument("--password", default="client")
    parser.add_argument("--start-services", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--adult-path", type=Path, default=default_adult_path())
    parser.add_argument("--acs-path", type=Path, default=default_acs_path())
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--max-rows", type=int)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--warmup-runs", type=int, default=1)
    parser.add_argument("--output", type=Path)
    return parser.parse_args()


def main() -> None:  # noqa: C901
    args = parse_args()
    if args.repetitions < 1 or args.warmup_runs < 0:
        raise SystemExit("--repetitions must be at least 1 and --warmup-runs cannot be negative.")
    if not args.start_services:
        raise SystemExit("The concurrency benchmark must start services to control its execution configurations.")

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    specs = [DatasetSpec("adult", args.adult_path), DatasetSpec("acs_income", args.acs_path)]
    for spec in specs:
        if not spec.path.exists():
            raise SystemExit(f"Dataset not found: {spec.path}. Run benchmark/scripts/main.py first.")
    frames = {
        "adult": limit_rows(load_adult(args.adult_path), args.max_rows),
        "acs_income": limit_rows(load_acs_income(args.acs_path), args.max_rows),
    }
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    work_dir = RESULTS_DIR / "work" / f"concurrency_{run_id}"
    output = args.output or RESULTS_DIR / f"concurrency_benchmark_{run_id}.json"
    result: dict[str, Any] = {
        "run_id": run_id,
        "started_at": datetime.now(UTC).isoformat(),
        "configuration": {
            "mechanism": LAPLACE,
            "format": "csv",
            "scenarios": SCENARIOS,
            "repetitions": args.repetitions,
            "warmup_runs": args.warmup_runs,
            "max_rows": args.max_rows,
        },
        "datasets": [
            {
                "name": spec.name,
                "path": str(spec.path),
                "sha256": file_sha256(spec.path),
                "rows": len(frames[spec.name]),
            }
            for spec in specs
        ],
        "batches": [],
    }

    success = True
    try:
        for scenario in SCENARIOS:
            logger.info("Starting scenario %s.", scenario["name"])
            stop_services()
            environment = compose_environment(
                True, eager=scenario["eager"], worker_concurrency=scenario["workers"] or None
            )
            services = ("postgres", "redis", "rabbitmq", "web_app") if scenario["eager"] else None
            start_services(environment, services)
            wait_for_api(args.api_url, args.timeout)
            login_api = (
                BenchmarkApi.login(args.api_url, args.email, args.password, args.poll_interval, args.timeout)
                if not args.token
                else BenchmarkApi(args.api_url, args.token, args.poll_interval, args.timeout)
            )
            try:
                token = login_api.client.headers["Authorization"].removeprefix("Bearer ")
            finally:
                login_api.close()
            for trial in range(1, args.warmup_runs + args.repetitions + 1):
                warmup = trial <= args.warmup_runs
                repetition = trial - args.warmup_runs if not warmup else -trial
                for spec in specs:
                    input_path = work_dir / spec.name / "input.csv"
                    input_path.parent.mkdir(parents=True, exist_ok=True)
                    if not input_path.exists():
                        write_frame(frames[spec.name], input_path, "csv")
                    batch = run_batch(
                        args, spec, input_path, list(frames[spec.name].columns), scenario, repetition, warmup, token
                    )
                    result["batches"].append(batch)
                    result["summary"] = summarize(result["batches"])
                    output.parent.mkdir(parents=True, exist_ok=True)
                    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    except Exception:
        success = False
        raise
    finally:
        result["finished_at"] = datetime.now(UTC).isoformat()
        result["summary"] = summarize(result["batches"])
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        if success:
            logger.info("Concurrency benchmark completed successfully. Stopping Docker Compose services...")
            stop_services()
            logger.info("Results: %s", output)


if __name__ == "__main__":
    main()
