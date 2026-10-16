# Benchmark suite

This directory contains reproducible experiments for the FRIDA processing
pipeline using Adult Census and ACSIncome. Processing and concurrency use the
one-million-row ACSIncome dataset; machine-learning inputs use only ACSIncome
California.
`benchmark/data/` and `benchmark/results/` are ignored by Git.

## Setup

```powershell
uv sync --group benchmark
```

`benchmark/main.py` checks for the required datasets before it starts the
experiments. If either is missing, it automatically runs the preparation
scripts. The resulting files are:

- `benchmark/data/adult/adult.csv`
- `benchmark/data/acsincome/one_million_line/acs_income.csv`
- `benchmark/data/acsincome/joined/California.csv`

To download and prepare datasets without running benchmarks, use:

```powershell
uv run --group benchmark python benchmark/scripts/main.py
```

The runners start Docker Compose, rebuild the image when dependencies change,
and wait for the API by default. Seeded credentials are `client@client.com` and
`client`.

## Run all experiments

```powershell
uv run --group benchmark python benchmark/main.py --include-encryption-baseline
```

This runs processing first and concurrency second. Processing also prepares the
datasets for the separate machine-learning benchmark.

The orchestrator accepts these options:

| Option | Purpose | Default |
| --- | --- | --- |
| `--processing-repetitions N` | Measured repetitions of the processing benchmark. | `5` |
| `--concurrency-repetitions N` | Measured repetitions of each concurrency scenario. | `3` |
| `--warmup-runs N` | Initial runs excluded from the summaries. | `1` |
| `--max-rows N` | Deterministically limit both datasets to `N` rows. | Complete dataset |
| `--include-encryption-baseline` | Add the plaintext-versus-encrypted processing baseline. | Disabled |

For example, this runs ten processing repetitions, five concurrency repetitions,
and two warm-ups:

```powershell
uv run --group benchmark python benchmark/main.py `
  --processing-repetitions 10 `
  --concurrency-repetitions 5 `
  --warmup-runs 2 `
  --include-encryption-baseline
```

For a smoke test:

```powershell
uv run --group benchmark python benchmark/main.py `
  --max-rows 500 --processing-repetitions 1 `
  --concurrency-repetitions 1 --warmup-runs 0 `
  --include-encryption-baseline
```

Remove `--max-rows` for the complete research datasets.

## Processing benchmark

```powershell
uv run --group benchmark python benchmark/run_processing_benchmark.py `
  --include-encryption-baseline
```

The main matrix submits CSV, JSON, XLSX, and SQLite inputs for both datasets,
using Laplace and Gaussian differential privacy at `epsilon=1.0`. Gaussian also
uses `delta=1e-5`.

The normal matrix encrypts uploads. `--include-encryption-baseline` adds a
representative plaintext comparison for CSV, Laplace, and `epsilon=1.0` on both
datasets. It isolates encryption-key and file-encryption overhead. Plaintext is
permitted only while `BENCHMARK_MODE=true`, which the runner provides to Docker
Compose.

The default is one warm-up and five measured repetitions. Warm-ups remain in
the JSON for traceability but are excluded from summaries. Summaries include
count, mean, and sample standard deviation for job totals, download totals,
pipeline phases, and RSS deltas.

Every active phase contains `rss_measurements`, with a process ID and RSS at
start and end. `queue_wait` has no RSS sample because it measures time between
API dispatch and worker execution.

| Option | Purpose |
| --- | --- |
| `--max-rows N` | Deterministically sample each dataset. |
| `--repetitions N` | Measured runs; default `5`. |
| `--warmup-runs N` | Warm-up runs; default `1`. |
| `--include-encryption-baseline` | Add encrypted versus plaintext comparison. |
| `--no-prepare-ml-datasets` | Skip ML input preparation. |
| `--ml-acs-path PATH` | ACSIncome input for ML preparation; defaults to California. |
| `--no-start-services` | Use existing services. It cannot be used for the plaintext baseline. |
| `--output PATH` | Set the result JSON path. |

## Machine-learning input preparation

Processing creates an ML package by default. It uses Adult Census and the
California ACSIncome dataset (not the one-million-row consolidated ACSIncome
file). For each dataset it produces one original CSV and eight anonymized CSVs:

To prepare only the ML datasets, without running processing or concurrency
benchmarks, use:

```powershell
uv run --group benchmark python benchmark/prepare_ml_datasets.py
```

| Mechanism | Epsilon values |
| --- | --- |
| Laplace | `0.1`, `0.5`, `1.0`, `5.0` |
| Gaussian | `0.1`, `0.5`, `1.0`, `5.0` |

Files are written to:

```text
benchmark/results/ml_datasets/<run_id>/<dataset>/
```

Each dataset directory contains `original.csv` and files named
`<mechanism>_epsilon_<value>.csv`. The root `manifest.json` records paths,
SHA-256 hashes, selected features, mechanism parameters, task IDs, and timings.

`income_label` remains unchanged in all versions; all other columns are
anonymized. This lets the ML benchmark evaluate original and anonymized feature
sets against the same labels. Feature engineering, train/test splits, model
training, inference, and predictive metrics are handled by the ML benchmark.

ACSIncome categorical features are numeric codes. The ML preparation script
stores them as explicit textual identifiers (for example, `SEX_1.0` and
`MAR_5.0`) in both the original and anonymized CSVs. This makes the unchanged
API apply randomised response instead of numerical noise and prevents
downstream CSV readers from inferring those features as continuous. The
manifest records the categorical and numerical column lists; one-hot encoding
remains the responsibility of the downstream ML pipeline.

## Concurrency benchmark

```powershell
uv run --group benchmark python benchmark/run_concurrency_benchmark.py
```

It uses encrypted CSV uploads with Laplace and `epsilon=1.0` for both datasets.

| Scenario | Execution | Concurrent jobs | Worker slots |
| --- | --- | ---: | ---: |
| `eager_sequential` | Inline API execution | 1 | 0 |
| `celery_1_worker_sequential` | Celery | 1 | 1 |
| `celery_1_worker_concurrent` | Celery | 4 | 1 |
| `celery_2_workers_concurrent` | Celery | 4 | 2 |
| `celery_4_workers_concurrent` | Celery | 4 | 4 |

Eager mode runs tasks in the API process without a broker or worker. Celery
scenarios restart Compose to control worker slots. Results include client batch
duration, task duration, and queue-wait time. Defaults are one warm-up and
three measured repetitions.

## Results and lifecycle

Processing results are written to:

```text
benchmark/results/processing_benchmark_<UTC timestamp>.json
```

They contain raw `processing` records, aggregate `summary` values, and an
`ml_datasets` package manifest. Concurrency results are written to
`benchmark/results/concurrency_benchmark_<UTC timestamp>.json` and contain raw
`batches` plus a `summary`. Temporary inputs and downloaded artifacts remain in
`benchmark/results/work/<run_id>/`.

### Processing result metrics

Each item in `processing` identifies the dataset, input format, mechanism,
`epsilon`, optional `delta`, repetition, warm-up status, upload-encryption
status, input size, dataset ID, task ID, and saved artifact path. It includes
the complete anonymization timing object and the timing object for the
downloaded artifact.

| Field | Meaning |
| --- | --- |
| `duration_ms` | End-to-end task time from request handling to output availability. |
| `overhead_ms` | Time not assigned to a named phase. |
| `phases.<name>.duration_ms` | Active duration of a pipeline phase. |
| `phases.<name>.start` / `end` | UTC boundaries for the phase. |
| `phases.<name>.rss_measurements` | RSS start, end, delta, and process ID for each phase invocation. |
| `download.timing.duration_ms` | Total application-side download time. |
| `download.bytes_downloaded` | Size of the downloaded output artifact. |

The processing `summary` groups measured records by dataset, format, mechanism,
`epsilon`, `delta`, and `encryption_enabled`. It reports failed trials plus
`count`, `mean`, and sample `stddev` for job duration, download duration, each
phase duration, and the RSS deltas observed for that phase.

The encryption baseline appears as groups where `encryption_enabled` is
`false`. Compare them with the matching encrypted CSV/Laplace/`epsilon=1.0`
groups to estimate encryption overhead.

### Machine-learning package metrics

`ml_datasets` identifies the package directory and its `manifest.json`. The
manifest records the target column, selected feature columns, row count,
original-file hash, and, for every anonymized version, its mechanism, epsilon,
delta, task ID, download timing, and SHA-256 hash.

### Concurrency result metrics

Each `batches` item records the scenario, execution mode, configured worker
slots, concurrent job count, repetition, warm-up status, and `wall_duration_ms`
for the complete batch. Each job within the batch records its dataset ID, task
ID, client-observed duration, and complete pipeline timing.

The concurrency `summary` reports `count`, `mean`, and sample `stddev` for:

- `batch_wall_duration_ms`: time to complete all jobs submitted together.
- `job_client_duration_ms`: request-to-completion time observed by each client.
- `job_pipeline_duration_ms`: timing total persisted by the application.
- `queue_wait_ms`: time awaiting Celery worker execution.

Docker Compose stops after a fully successful runner and remains running after
a failure so its logs can be inspected.
