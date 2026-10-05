"""Create the Adult Census and California ACSIncome ML datasets only."""

import argparse
import logging
import os
from datetime import UTC, datetime
from pathlib import Path

from run_processing_benchmark import (
    DatasetSpec,
    default_adult_path,
    default_ml_acs_path,
    limit_rows,
    load_acs_income,
    load_adult,
    prepare_ml_datasets,
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://localhost:8000/api/v1")
    parser.add_argument("--token", default=os.getenv("BENCHMARK_API_TOKEN"))
    parser.add_argument("--email", default=os.getenv("BENCHMARK_API_EMAIL", "client@client.com"))
    parser.add_argument("--password", default=os.getenv("BENCHMARK_API_PASSWORD", "client"))
    parser.add_argument("--start-services", action=argparse.BooleanOptionalAction, default=True)
    parser.add_argument("--adult-path", type=Path, default=default_adult_path())
    parser.add_argument("--ml-acs-path", type=Path, default=default_ml_acs_path())
    parser.add_argument("--poll-interval", type=float, default=1.0)
    parser.add_argument("--timeout", type=float, default=900.0)
    parser.add_argument("--max-rows", type=int)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    specs = [DatasetSpec("adult", args.adult_path), DatasetSpec("acs_income", args.ml_acs_path)]
    for spec in specs:
        if not spec.path.exists():
            raise SystemExit(f"Dataset not found: {spec.path}. Run benchmark/scripts/main.py first.")

    logging.info("Loading ML source datasets.")
    frames = {
        "adult": limit_rows(load_adult(args.adult_path), args.max_rows),
        "acs_income": limit_rows(load_acs_income(args.ml_acs_path), args.max_rows),
    }
    run_id = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    result = prepare_ml_datasets(args, specs, frames, run_id)
    if result["successful"]:
        logging.info("Machine-learning datasets are ready: %s", result["manifest_path"])
    else:
        raise SystemExit(f"Machine-learning dataset preparation failed. Manifest: {result['manifest_path']}")


if __name__ == "__main__":
    main()
