# Processing benchmark

`run_processing_benchmark.py` measures the platform pipeline for Adult Census
and ACSIncome. It writes a JSON file containing the task timings returned by
the API.

## Setup

Install the benchmark dependency group and prepare the datasets:

```powershell
uv sync --group benchmark
uv run --group benchmark python benchmark/scripts/main.py
```

The preparation scripts write Adult Census to `benchmark/data/adult/adult.csv`
and the consolidated one-million-row ACSIncome dataset to
`benchmark/data/acsincome/one_million_line/acs_income.csv`.

`benchmark/data/` and `benchmark/results/` are ignored by Git.

## Run

The script starts Docker Compose and waits for `/api/v1/health/ping` by default.
It logs in with the seeded user unless another token or credentials are supplied:

```text
email: client@client.com
password: client
```

Use a small sample first:

```powershell
uv run --group benchmark python benchmark/run_processing_benchmark.py --max-rows 500
```

Remove `--max-rows` for the complete datasets. When all 16 configurations
succeed, the script stops the Docker Compose services that it started and prints
a success message. Services remain running after failures or when
`--no-start-services` is used.

| Option | Purpose |
| --- | --- |
| `--no-start-services` | Use already-running API and workers. |
| `--api-url URL` | Override `http://localhost:8000/api/v1`. |
| `--token TOKEN` | Use an existing access token. |
| `--email EMAIL --password PASSWORD` | Log in with another user. |
| `--adult-path PATH` / `--acs-path PATH` | Use alternative dataset files. |
| `--max-rows N` | Use a deterministic sample of each dataset. |
| `--output PATH` | Set the JSON output path. |

## Experiment design

For each dataset, the script writes equivalent CSV, JSON, XLSX, and SQLite
files. Each file is uploaded and anonymized once by each mechanism:

| Mechanism | Epsilon | Delta |
| --- | ---: | ---: |
| Laplace | 1.0 | — |
| Gaussian | 1.0 | `1e-5` |

This creates 16 processing records: two datasets × four formats × two
mechanisms. Every input includes the complete dataset schema, including its
income label, and every column is selected for anonymization.

After the anonymization task succeeds, the script downloads the anonymized
artifact in the same format and saves it under
`benchmark/results/work/<run_id>/anonymized/`. These files are available for
the machine-learning benchmark implementation.

Each successful record includes the dataset ID, anonymization task ID, selected
columns, uploaded size, mechanism parameters, saved artifact path, and the
complete timing objects persisted by the API. The anonymization timing includes
the job total, overhead, and each pipeline phase: `upload_reception`,
`validation_parsing`, `queue_wait`, `anonymization`,
`output_artifact_generation`, `result_persistence`, and
`availability_for_download`. The `download` field stores the download task ID,
duration data, and number of bytes retrieved.

## Results

Results are written to:

```text
benchmark/results/processing_benchmark_<UTC timestamp>.json
```

The file contains `configuration`, `datasets`, and `processing`. Failed runs
produce a record with the experiment parameters and an `error` field, allowing
the remaining configurations to continue.
