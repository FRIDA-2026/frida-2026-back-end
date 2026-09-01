# Changelog — Dataset Anonymization Review Corrections

Corrections applied to the reviewed PR for the dataset anonymization system
(FastAPI + Celery two-phase pipeline). Each entry maps to a review comment.

---

## `app/services/anonymization.py`

### 1. Use `get_dataset_for_update` in `submit_guided_anonymization`

**PR comment:** 1 — *"The endpoint uses get_dataset instead of get_dataset_for_update. Since get_dataset is read-only and does not check for ownership/modify authorization, any authenticated user can submit a guided anonymization request for a dataset owned by someone else and queue worker tasks."*

**Change:** `submit_guided_anonymization` now fetches the dataset via
`self.dataset_service.get_dataset_for_update(dataset_id, user)` instead of
`get_dataset`.

**Justification:** `get_dataset_for_update` enforces ownership (or admin) by
raising `AuthenticationException` (HTTP 401) when the caller is neither the
dataset owner (`uploaded_by_user_id`) nor an admin. The guided route mutates
the dataset (`status = PROCESSING`) and queues a worker task, so it is a write
operation and must be gated exactly like every other write path
(`upload_dataset`, `submit_anonymization`, image upload, etc.). This closes the
authorization gap where any authenticated user could trigger
anonymization work on someone else's dataset.

### 2. Null guard on `dataset.canonical_path`

**PR comment:** 2 — *"dataset.canonical_path is nullable. If it is None, calling os.path.exists(dataset.canonical_path) directly will raise a TypeError and crash the request, we should add a null guard check."*

**Change:** After the UPLOADED status check, the route now rejects datasets with
a missing canonical file:

```python
if not dataset.canonical_path:
    raise ValidationException("Dataset has no raw file to anonymize. Upload a file first.")
```

**Justification:** `Dataset.canonical_path` is `Mapped[str | None]`, so a
`None` value flows straight into `os.path.exists(None)` /
`os.path.getsize(None)` and crashes the request with an unhandled `TypeError`
(500). The guard converts that into a clean, actionable 400. It also protects
`_dispatch_standalone_anonymization`, which receives `canonical_path` as a
mandatory argument.

### 3. Enforce active built-in profile

**PR comment:** 3 — *"The PR description indicates that this route strictly relies on the three seeded built-in profiles. However, we do not verify if the profile retrieved from the database is active and built-in. will be good enforce this check."*

**Change:** After the "profile not found" check, the route now validates the
profile's flags:

```python
if not profile.is_builtin or not profile.is_active:
    raise ValidationException(f"Privacy profile {request.profile_id} is not an active built-in profile.")
```

**Justification:** `PrivacyProfile` carries `is_builtin` and `is_active`
columns, and users can create custom profiles. The route is documented as
strictly supporting the three seeded built-in profiles, so allowing a
deactivated or user-created profile would (a) contradict the contract, (b) run
arbitrary user-supplied `strategy_params` through the DP strategy without the
seeded-profile guarantee, and (c) let deactivated profiles keep driving worker
tasks. The check fails closed with a 400.

### 4. Validate columns and strategy params before persisting/scheduling

**PR comment:** 4 — *"We should validate the column selection and ensure that the strategy parameters (e.g. epsilon) are valid using the existing service validator validate_config before persisting the task and scheduling it."*

**Change:** The route now calls the existing shared validator before creating
the `BackgroundTask` row:

```python
self.validate_config(request.columns, "differential_privacy", profile.strategy_params)
```

**Justification:** `submit_anonymization` already validates before enqueueing;
guided anonymization skipped that step entirely. Without it, an empty column
list or an out-of-range `epsilon` in a profile's `strategy_params` would only
fail later inside the Celery worker, after the task row is persisted and the
dataset status is flipped to PROCESSING — leaving the dataset stuck and the
user without immediate feedback. Validating up front (400 with per-field
details from `params_schema`) matches the existing `POST /anon/config`
behavior and avoids enqueueing doomed work. The `"differential_privacy"`
method is hardcoded to match the dispatch call, which the PR defines as the
only profile-backed strategy.

---

## `app/tasks/dataset.py`

### 5. `_reset_dataset_on_failure` keeps `UPLOADED` when the canonical file survives

**PR comment:** 5 — *"If the standalone/guided anonymization task fails (step 2 of the two-phase pipeline), _reset_dataset_on_failure resets the status to "METADATA_ONLY". Since the raw file has already been uploaded successfully during step 1, this forces the user to upload their CSV/Parquet from scratch on error. If the canonical Parquet file is still present on disk, we should keep/reset the status to UPLOADED so they can retry anonymization."*

**Change:** `_reset_dataset_on_failure` now decides the fallback status based on
whether the raw canonical Parquet is still on disk:

```python
if dataset.canonical_path and os.path.exists(dataset.canonical_path):
    dataset.status = DatasetStatus.UPLOADED.value
else:
    dataset.status = DatasetStatus.METADATA_ONLY.value
```

**Justification:** In the two-phase pipeline, step 1 writes the raw canonical
Parquet and sets UPLOADED; step 2 (standalone/guided anonymization) only writes
a *new* anonymized output and removes that output on failure — the raw file is
untouched. Resetting to METADATA_ONLY in that case forced users to re-upload
from scratch even though a perfectly good raw file existed, and it orphaned the
file on disk. Keeping UPLOADED lets them retry anonymization directly. The
`METADATA_ONLY` fallback is preserved for the cases where no usable file
exists: a failed step-1 upload (canonical_path not yet set) and a stale
`canonical_path` whose file is no longer on disk.

### 6. `_extract_column_stats` returns early on an empty schema

**PR comment:** 6 — *"If schema is empty (e.g. Parquet file has no columns), all_aggs will be empty, causing collect() to yield 0 rows and .row(0) to raise an IndexError. We should return early if schema is empty."*

**Change:** After `collect_schema()`, the function now returns early when the
schema has no columns:

```python
if len(schema) == 0:
    logger.warning(f"Dataset {canonical_path}: canonical file has no columns; returning empty stats.")
    return []
```

**Justification:** A Parquet with zero columns produces an empty `all_aggs`
list; `lazy_df.select([]).collect()` yields a 0-row frame and `.row(0)` raises
`OutOfBoundsError` (verified directly against Polars), crashing the worker
right after a successful upload. Returning `[]` keeps the task result contract
(`columns` list) intact and surfaces the odd file without a 500.

---

## Tests

- `tests/test_anonymization.py`
  - Updated `test_submit_guided_anonymization_success` to patch
    `get_dataset_for_update` (the method the endpoint now calls).
  - Added coverage: non-owner rejected (401), missing `canonical_path` (400),
    inactive profile (400), non-builtin profile (400), invalid profile params
    (`epsilon <= 0`, 400), and `_extract_column_stats` on an empty-schema
    Parquet returns `[]`.
- `tests/test_format_pipeline_contract.py`
  - `_reset_dataset_on_failure` keeps UPLOADED when the canonical file exists
    on disk, and falls back to METADATA_ONLY when the path is stale/missing.

Full suite: **597 passed, 4 xpassed** (pre-existing xfails).
