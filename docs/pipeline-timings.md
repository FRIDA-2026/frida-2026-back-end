# Pipeline timings

This document describes how dataset processing and download timings are recorded, persisted, and exposed by the application.

## Job model

Every timed operation is represented by a background task. Its existing `task_id` is also used as the `job_id` in timing data. Each record includes the related `dataset_id` and, for anonymization jobs, the selected `algorithm` and `params`.

Upload and later anonymization are separate jobs. The elapsed time between those user requests is deliberately excluded from timing data. Anonymization jobs include `source_upload_job_id` when they are based on an earlier upload.

Each download creates a separate `DOWNLOAD` task. It does not replace the dataset's anonymization task.

Timing records are persisted in `background_tasks.meta_data.timing` and are available through `GET /api/v1/tasks/{task_id}`. Timing events are also emitted as JSON Lines by the API and Celery worker processes.

## Processing phases

| Phase | Description |
| --- | --- |
| `upload_reception` | Receives and securely stores the submitted file. |
| `validation_parsing` | Detects the format, reads the data, and validates it. |
| `queue_wait` | Measures the period from task dispatch to worker execution. |
| `anonymization` | Applies the selected anonymization algorithm. |
| `output_artifact_generation` | Writes the output Parquet artifact. |
| `result_persistence` | Updates the dataset and background task records. |
| `availability_for_download` | Verifies the generated artifact after persistence. |

An upload-only job does not contain `anonymization`. An anonymization job based on an existing upload does not contain `upload_reception`.

## Download phases

| Phase | Description |
| --- | --- |
| `download_preparation` | Locates the artifact and prepares the response stream. |
| `format_generation` | Converts data when required and actively generates the response chunks. |

Download timing measures application work. Client backpressure and waiting between streamed chunks can contribute to `overhead_ms`; the result is not an isolated network transfer measurement.

## Timing response

`GET /api/v1/tasks/{task_id}` exposes the persisted data in the `timing` field:

```json
{
  "job_id": "...",
  "dataset_id": 6,
  "start": "2026-09-18T20:24:31.032461+00:00",
  "end": "2026-09-18T20:24:31.416958+00:00",
  "duration_ms": 384.497,
  "overhead_ms": 45.449,
  "outcome": "success",
  "algorithm": "differential_privacy",
  "params": {"epsilon": 1.0},
  "phases": {
    "anonymization": {
      "start": "...",
      "end": "...",
      "duration_ms": 120.0,
      "outcome": "success"
    }
  }
}
```

Job and phase fields have the following meaning:

- `start` and `end` are UTC timestamps.
- `duration_ms` is the elapsed active duration in milliseconds.
- `outcome` is the final state for the job or phase.
- `overhead_ms` covers work not assigned to a named phase, including scheduling, cleanup, and framework work.
- `bytes_sent` is present for download jobs.
- `source_job_id` and `source_upload_job_id` link related jobs when applicable.

At the job level, the expected relationship is:

```text
duration_ms = sum(phase.duration_ms) + overhead_ms
```

Values are subject to millisecond rounding.

Some phases may run more than once for streaming algorithms. For these phases, `duration_ms` is the sum of active calls, while `start` and `end` span from the first call to the last. Therefore, `end - start` is not necessarily equal to the phase `duration_ms`.
