"""Run processing and concurrency benchmarks in sequence."""

import argparse
import logging
import subprocess
import sys
from pathlib import Path

BENCHMARK_DIR = Path(__file__).resolve().parent
REQUIRED_DATASETS = (
    BENCHMARK_DIR / "data" / "adult" / "adult.csv",
    BENCHMARK_DIR / "data" / "acsincome" / "one_million_line" / "acs_income.csv",
    BENCHMARK_DIR / "data" / "acsincome" / "joined" / "California.csv",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-rows", type=int, help="Use the same deterministic sample in both benchmarks.")
    parser.add_argument("--processing-repetitions", type=int, default=5)
    parser.add_argument("--concurrency-repetitions", type=int, default=3)
    parser.add_argument("--warmup-runs", type=int, default=1)
    parser.add_argument("--include-encryption-baseline", action="store_true")
    return parser.parse_args()


def command(script: str, repetitions: int, args: argparse.Namespace) -> list[str]:
    result = [
        sys.executable,
        str(Path(__file__).with_name(script)),
        "--repetitions",
        str(repetitions),
        "--warmup-runs",
        str(args.warmup_runs),
    ]
    if args.max_rows is not None:
        result.extend(["--max-rows", str(args.max_rows)])
    return result


def ensure_datasets() -> None:
    missing = [path for path in REQUIRED_DATASETS if not path.is_file()]
    if not missing:
        return

    logging.info("Benchmark datasets are missing. Preparing them before the experiments.")
    subprocess.run([sys.executable, str(BENCHMARK_DIR / "scripts" / "main.py")], check=True)
    still_missing = [path for path in REQUIRED_DATASETS if not path.is_file()]
    if still_missing:
        missing_paths = ", ".join(str(path) for path in still_missing)
        raise RuntimeError(f"Dataset preparation completed without creating: {missing_paths}")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    args = parse_args()
    ensure_datasets()
    processing = command("run_processing_benchmark.py", args.processing_repetitions, args)
    if args.include_encryption_baseline:
        processing.append("--include-encryption-baseline")
    subprocess.run(processing, check=True)
    subprocess.run(command("run_concurrency_benchmark.py", args.concurrency_repetitions, args), check=True)
    logging.info("All benchmarks completed successfully.")


if __name__ == "__main__":
    main()
