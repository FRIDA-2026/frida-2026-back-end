# Benchmark runner

`run_benchmark.py` runs machine learning and platform-processing experiments
against the real application API. It writes one JSON file with the raw results.

## Setup

Install the benchmark dependency group and download the source datasets:

```powershell
uv sync --group benchmark
uv run --group benchmark python benchmark/scripts/main.py
```

The dataset scripts store Adult Census Income at `benchmark/data/adult/adult.csv`.
They obtain ACSIncome through Folktables from the 2018 1-Year survey for the
configured states, join the feature and label files for each state, then write the
consolidated dataset to `benchmark/data/acsincome/one_million_line/acs_income.csv`.
Adult is downloaded through KaggleHub.

`benchmark/data/` and `benchmark/results/` are ignored by Git.

## Running the benchmark

The script starts Docker Compose services and waits for `/api/v1/health/ping`
by default. It logs in with the seeded user unless different credentials or a
token are supplied:

```text
email: client@client.com
password: client
```

Use a small sample to verify the environment:

```powershell
uv run --group benchmark python benchmark/run_benchmark.py --max-rows 500
```

Remove `--max-rows` for a full run. The default is one repetition. Use
`--repetitions N` to repeat each machine learning configuration with different,
deterministic train/test splits.

Override the seeded credentials with environment variables:

```powershell
$env:BENCHMARK_API_EMAIL = "user@example.com"
$env:BENCHMARK_API_PASSWORD = "<password>"
uv run --group benchmark python benchmark/run_benchmark.py
```

An existing `BENCHMARK_API_TOKEN` or `--token` can be used instead. The script
does not stop Docker Compose services after completion.

| Option | Purpose |
| --- | --- |
| `--no-start-services` | Use already-running API and workers. |
| `--api-url URL` | Override `http://localhost:8000/api/v1`. |
| `--token TOKEN` | Use an existing access token. |
| `--email EMAIL --password PASSWORD` | Log in with another user. |
| `--adult-path PATH` / `--acs-path PATH` | Use alternative dataset files. |
| `--skip-ml` | Run only the processing experiment. |
| `--skip-processing` | Run only the machine learning experiment. |
| `--output PATH` | Set the JSON output path. |

## Machine learning experiment

For every dataset and repetition, the runner creates one stratified 80/20
train/test split using the configured seed. The test split remains original for
each comparison.

The baseline trains on the original training split. For each Laplace privacy
budget (`0.1`, `0.5`, `1.0`, and `5.0`), the runner uploads the training split,
anonymizes every feature column, downloads the anonymized CSV, and trains the
same models on it. The target (`income_label`) and `benchmark_row_id` are never
selected for anonymization. The row identifier lets the runner restore the
original target after download.

Models follow the research specification:

- KNN
- Gaussian Naive Bayes
- Random Forest
- Linear Regression, converted to binary classes with threshold `0.5`
- Multilayer Perceptron
- AdaBoost

For every model, the runner stores accuracy, F1-score, Cohen's kappa, MCC,
precision, and recall. A model-specific error does not discard results from
other models.

## Processing experiment

For every dataset, the runner writes equivalent CSV, JSON, XLSX, and SQLite
files. Each is uploaded through the Differential Privacy endpoint with epsilon
`1.0`, then downloaded in the same format.

Each format contains two timing records:

1. Anonymization: `upload_reception`, `validation_parsing`, `queue_wait`,
   `anonymization`, `output_artifact_generation`, `result_persistence`, and
   `availability_for_download`.
2. Download: `download_preparation` and `format_generation`.

The local conversion that creates the input files is outside the measured
platform timings. The result records uploaded file size, task IDs, all phases,
job totals, and overhead.

## Result file

The output is written to `benchmark/results/benchmark_<UTC timestamp>.json`.
It contains:

```text
configuration
datasets
machine_learning[]
processing[]
```

`datasets` records source path, hash, number of rows, and number of columns.
`machine_learning` contains baseline and Laplace metric records, with the jobs
used to obtain each anonymized training split. `processing` contains timing
records for each input/output format.

All phase and job timings follow
[`docs/pipeline-timings.md`](../docs/pipeline-timings.md). `duration_ms` is the
job duration and `overhead_ms` accounts for time not assigned to a named phase.
