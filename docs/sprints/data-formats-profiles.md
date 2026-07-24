# Sprint Cards — Data Formats + Privacy Profiles

> Target: November 2026. 9 sprints (2-week), starting Jul 27.
> Team: TL + 3 juniors (J1, J2, J3).
> Repo labels: `sprint-1`..`sprint-9`, `format`, `pipeline`, `profiles`, `junior-a`, `junior-b`, `junior-c`.

---

## Sprint 1 — Foundation (Jul 27 – Aug 7)

### Card 1.1 — FormatReader / FormatWriter interfaces

**Who:** TL
**Label:** `pipeline`
**Depends on:** Nothing

Create `app/services/formats/base.py` with:

```python
class Format(enum.Enum):
    CSV = "csv"
    XLSX = "xlsx"
    XLS = "xls"
    JSON = "json"
    PARQUET = "parquet"
    SQLITE = "sqlite"

class FormatReader(ABC):
    @abstractmethod
    def read(self, path: str) -> pl.DataFrame: ...
    @abstractmethod
    def read_batches(self, path: str, batch_size: int) -> Generator[pl.DataFrame, None, None]: ...
    @staticmethod
    def detect(path: str, content: bytes | None = None) -> Format: ...

class FormatWriter(ABC):
    @abstractmethod
    def write(self, df: pl.DataFrame, path: str) -> str: ...
```

**Accept:**
- Interfaces frozen and merged.
- `FormatReaderCsv` adapter: reads existing `.csv` files through the new interface.
- `FormatWriterCsv`: writes `.csv` output.
- `detect()` uses extension first, content sniffing fallback, user override param.
- Existing tests still pass.

---

### Card 1.2 — Migration: `file_path` → `canonical_path`, add `original_format`

**Who:** J3 (under TL spec)
**Label:** `pipeline`
**Depends on:** Card 1.1 (interface shape known, don't need it merged to start)

Create Alembic migration:

- Rename `datasets.file_path` → `datasets.canonical_path`
- Add `datasets.original_format` column: `VARCHAR(10)`, default `"csv"`, not null
- Update `Dataset` model: rename field, add `original_format` field
- Update `DatasetStatus` — no changes needed (METADATA_ONLY / PROCESSING / PROCESSED stays)

**Accept:**
- Migration runs up and down cleanly.
- `DatasetGetResponse` exposes `original_format`.
- All `file_path` references in codebase renamed (models, services, repos, tasks, tests).

---

### Card 1.3 — Rename `file_path` references across the codebase

**Who:** J2
**Label:** `pipeline`
**Depends on:** Card 1.2 (migration spec known)

Find and update every reference to `file_path` in:

- `app/services/dataset.py` — `download_dataset()`, `delete_dataset()`, preview logic
- `app/services/anonymization.py` — `_dispatch_chain()`, `submit_anonymization()`
- `app/tasks/dataset.py` — `_update_dataset_file_path_and_algorithm()` → rename to `_update_canonical_path()`
- `app/tasks/certificate.py` — if it references file_path
- All tests in `tests/`
- API response schemas

**Accept:**
- `git grep file_path -- app/ tests/` returns only the migration file and old reference comments.
- CI passes.

---

### Card 1.4 — Dev environment + test data

**Who:** J1
**Label:** `pipeline`
**Depends on:** Nothing

- Create sample files in `tests/fixtures/` (git LFS or ignored from commit if large):
  - `sample.csv` (5 rows + header)
  - `sample.xlsx` (multiple sheets)
  - `sample.xls` (old format)
  - `sample.json` (array-of-objects)
  - `sample.ndjson` (line-delimited)
  - `sample.parquet`
  - `sample.sqlite`
  - `malformed.csv` (row count mismatch)
  - `empty.csv` (header only)
  - `empty.xlsx` (no data)
- Document how to run Celery locally (docker-compose for RabbitMQ + Redis, or inline task testing)

**Accept:**
- All team members can upload → Celery process → download a CSV end-to-end.
- Fixtures committed and reusable across format tests.

---

### Card 1.5 — Trace the full pipeline (documentation)

**Who:** J1
**Label:** `pipeline`
**Depends on:** Card 1.4 (needs running env)

Write a `docs/pipeline-flow.md` that documents every step:

```
Upload → /api/v1/datasets/{id}/proportional (or other strategy)
  → AnonymizationService.submit_anonymization()
    → encrypt .enc temp file
    → create BackgroundTask row
    → dispatch Celery chain:
        [0] process_dataset_task (validate CSV header)
        [1] anonymize_and_persist_task (decrypt, anonymize, write CSV, update DB)
    → generate_certificate_for_dataset()
```

Mark every place that assumes CSV — these are the refactor targets.

**Accept:**
- Documented and shared with the team.
- TL reviews and annotates with refactoring approach for each CSV assumption.

---

## Sprint 2 — Pipeline Rewrite (Aug 10 – Aug 21)

### Card 2.1 — Pipeline rewrite: FormatReader integration + Parquet canonical output (merged)

**Who:** TL
**Label:** `pipeline`
**Depends on:** Card 1.1 (FormatReader merged)

Replace CSV-specific logic across the entire pipeline in one coherent pass:

**`process_dataset_task`:**
- Remove `_read_csv_strict()` — use `FormatReader.detect()` + `reader.read()`
- Validation: detect format, check file is parseable, return columns list
- Signature unchanged: `{status, dataset_id, file_path (encrypted), encryption_token, columns, file_size_mb}`

**`anonymize_and_persist_task`:**
- Change `_build_output_path()` → `.parquet` extension
- Anonymized result written as Parquet (non-streaming: `pl.DataFrame.write_parquet()`; streaming: pyarrow `ParquetWriter` — each batch = row group)
- Rename `_update_dataset_file_path_and_algorithm()` → `_update_canonical_path_and_algorithm()`

**Streaming path:**
- Replace `_iter_decrypted_batches()` with `FormatReader.read_batches()`
- Replace `_stream_masked_batches_to_csv()` with pyarrow `ParquetWriter`
- Two-pass DP streaming preserved (already batch-iterator-based)

**Accept:**
- CSV flows through the full chain and produces `.parquet` canonical.
- Large CSV (>20MB) streams through anonymization without full memory load.
- `canonical_path` column stores `.parquet` path.
- Non-streaming tests (Excel, JSON) can plug in once their FormatReaders exist.

---

### Card 2.2 — Two-phase pipeline: split upload from anonymization

**Who:** TL
**Label:** `pipeline`
**Depends on:** Card 2.1

Split the current one-shot upload+anonymize chain so the profile flow can stop between upload and anonymization to let the user review recommendations:

- **New `DatasetStatus.UPLOADED`** — raw canonical Parquet stored, schema inferred, awaiting anonymization
- **New endpoint `POST /datasets/{id}/upload`** — upload any format, run `process_dataset_task` standalone (not chained with anonymization), set status `UPLOADED`, return `{columns, dtypes, null_counts, file_size_mb}`
- **Modified anonymization endpoints** — accept a dataset already in `UPLOADED` status, dispatch `anonymize_and_persist_task` as a standalone task (not chained), set status `PROCESSED` on completion
- **Green path preserved** — the one-shot upload+anonymize chain (currently `submit_anonymization`) still works for users who already know their strategy+columns

**Accept:**
- Upload an Excel file → status goes `UPLOADED`, schema returned.
- Call anonymization on the UPLOADED dataset → status goes `PROCESSED`, canonical updated.
- One-shot upload+anonymize path still works identically.

---

### Card 2.3 — Update `DatasetService.download_dataset()` + `preview_dataset()` to read Parquet

**Who:** J1
**Label:** `pipeline`
**Depends on:** Card 2.1 (needs Parquet output to exist)

- Change `pl.read_csv(fp)` → `pl.read_parquet(fp)` in `preview_dataset()`
- Change `download_dataset()` to read canonical Parquet and convert on-the-fly
- Add `?format=` query parameter to the download endpoint (accepts `csv` only for Sprint 2; extends to other formats in Sprint 3)
- Media type dynamic based on `?format=` parameter

**Accept:**
- `/api/v1/datasets/{id}/download` returns a valid CSV from Parquet canonical.
- `/api/v1/datasets/{id}/preview` returns correct preview from Parquet.

---

### Card 2.4 — Write test specs for new pipeline (spec-first)

**Who:** J2 + J3
**Label:** `pipeline`
**Depends on:** Card 2.1 (spec known from interface)

Write tests against the FormatReader/Writer interface and the expected pipeline behavior BEFORE TL finishes Card 2.1. These tests define the contract:

- `test_canonical_is_parquet`: after anonymization, `canonical_path` ends with `.parquet`, `pl.read_parquet()` succeeds
- `test_original_format_preserved`: `dataset.original_format` matches uploaded format
- `test_preview_reads_parquet`: preview returns correct column stats from Parquet
- `test_download_format_param`: `?format=csv` produces valid CSV
- `test_status_flow`: upload → UPLOADED → anonymize → PROCESSED
- `test_backward_compat`: CSV upload through new pipeline produces same anonymized data

Use mocks for the pipeline tasks (test against the service layer, not Celery).

**Accept:**
- Tests exist and are reviewable by end of Sprint 2.
- They may fail against the WIP pipeline — they're the spec. Passing is Sprint 3's goal.

---

## Sprint 3 — Excel + JSON + Parquet Native (Aug 24 – Sep 4)

### Card 3.1 — Excel reader + writer

**Who:** J1
**Label:** `format`
**Depends on:** Card 1.1 (FormatReader interface)

Implement `FormatReaderExcel` in `app/services/formats/excel.py`:

- `read(path)`: openpyxl → extract data from specified sheet (default: first) → return `pl.DataFrame`
- `read_batches(path)`: iterate through rows in chunks (Excel doesn't natively stream, but read in page-sized groups)
- `detect(filename, content)`: return `Format.XLSX` or `Format.XLS` for `.xlsx`/`.xls`
- Sheet selection: accept `sheet_name` parameter (default `None` = first sheet)
- Type mapping: dates → pl.Datetime, numbers → pl.Float64, strings → pl.Utf8
- Edge cases (TL provides decision, J1 implements):
  - Formulas: read computed value
  - Merged cells: raise clear error
  - Password-protected: raise clear error
  - Empty sheets: return empty DataFrame

Implement `FormatWriterExcel` in same file:

- `write(df, path)`: `df.write_excel(path)` if available in Polars, else openpyxl
- Single sheet only for Sprint 3

**Accept:**
- Upload `.xlsx` → canonical Parquet → download `.xlsx` round-trips correctly.
- Sheet names are preserved in metadata.
- Tests for each edge case.

---

### Card 3.2 — JSON reader + writer

**Who:** J2
**Label:** `format`
**Depends on:** Card 1.1

Implement `FormatReaderJson` in `app/services/formats/json.py`:

- `read(path)`: detect line-delimited (`.ndjson`, `.jsonl`) vs array-of-objects → `pl.read_ndjson()` or `pl.read_json()`
- `read_batches(path)`: read line-by-line for ndjson, chunk at `batch_size` lines
- `detect()`: `.json` or `.ndjson` extension; content sniffing: first char `[` = array, `{` = line-delimited
- Edge cases:
  - Nested objects: flatten first level, error on deeper nesting
  - Empty array: return empty DataFrame
  - Mixed types per field: let Polars cast

Implement `FormatWriterJson`:

- `write(df, path)`: `df.write_ndjson()` for line-delimited, `df.write_json()` for array

**Accept:**
- Both JSON formats upload and download correctly.
- Round-trip tests pass.

---

### Card 3.3 — Parquet native + upload endpoint wiring + format detection

**Who:** J3
**Label:** `format`
**Depends on:** Card 2.2 (upload endpoint exists, needs Parquet reader)

Implement `FormatReaderParquet` + `FormatWriterParquet`:

- `read(path)`: `pl.read_parquet(path)`
- `read_batches(path)`: pyarrow `ParquetFile.iter_batches()`
- `write(df, path)`: `df.write_parquet(path)` — or zero-copy canonical on export
- `detect()`: `.parquet` extension

Wire upload endpoint to use format detection:

- Replace `_validate_csv_file()` with `FormatReader.detect()` — any format passes validation
- Store `original_format` in `Dataset.original_format` and `BackgroundTask.meta_data`
- All strategy-specific endpoints (`/proportional`, `/structure-aware`, etc.) accept any format
- Backward compat: `.csv` files work identically through the new detection

**Accept:**
- Upload `.parquet` → detected as Parquet → stored in `original_format`.
- Upload `.xlsx` → detected as Excel → processed correctly.
- `.csv` uploads behave identically to pre-refactor.
- Parquet download is zero-copy (serves canonical file directly).

---

## Sprint 4 — SQLite + Round-trip Matrix + Profiles Start (Sep 7 – Sep 18)

### Card 4.1 — SQLite reader + writer

**Who:** TL writes core, J1 wraps + tests
**Label:** `format`
**Depends on:** Card 1.1

TL writes `FormatReaderSqlite` (core in first 2 days):

- Accept `.sqlite` / `.db` / `.sqlite3` files
- Use `sqlite3` Python module: connect, query `sqlite_master` for tables, extract each table as DataFrame
- Single-table datasets: use the only table. Multi-table: error with clear message asking user to specify table
- Handle: BLOB → string, NULL → None, dates → ISO string

J1 wraps:
- `FormatWriterSqlite`: write DataFrame to new `.sqlite` file with CREATE + INSERT
- Write tests with known `.sqlite` files from `tests/fixtures/`

**Accept:**
- Upload `.sqlite` → canonical Parquet → download `.sqlite` round-trips correctly.
- Multi-table `.sqlite` file errors with actionable message.

**PostgreSQL dump parser deferred** to post-November. `.sql` extension detection returns a clear "PostgreSQL dumps are not yet supported — please export as CSV or Excel" message.

---

### Card 4.2 — Round-trip matrix tests

**Who:** J2
**Label:** `format`
**Depends on:** Card 3.1, 3.2, 3.3, 4.1

Write a parametrized test covering all format combinations:

```python
@pytest.mark.parametrize("upload_format", ["csv", "xlsx", "json", "parquet", "sqlite"])
@pytest.mark.parametrize("download_format", ["csv", "xlsx", "json", "parquet", "sqlite"])
def test_format_round_trip(upload_format, download_format):
    # upload sample.{upload_format}
    # process to canonical Parquet
    # download as {download_format}
    # verify data is valid and columns match
```

25 combinations. Run as CI nightly (skip slow ones in PR CI).

**Accept:**
- All 25 combinations tested and working.
- Failures produce clear diagnostics (which pair, what error).
- Known limitations documented (e.g. "Excel→SQLite: date precision loss").

---

### Card 4.3 — Privacy Profile model + migration

**Who:** J3
**Label:** `profiles`
**Depends on:** Nothing (standalone — can start Sprint 4 even if Formats isn't done)

Create `app/models/privacy_profile.py`:

```python
class PrivacyLevel(str, Enum):
    HIGH_PRIVACY = "high_privacy"
    BALANCED = "balanced"
    HIGH_UTILITY = "high_utility"

class PrivacyProfile(BaseModel):
    __tablename__ = "privacy_profiles"
    name: str  # human-readable
    level: PrivacyLevel
    strategy_params: dict  # {"proportional": {"alpha": 0.5}, ...}
    is_builtin: bool  # protected from deletion
    owner_id: int | None  # FK to users (None for built-in)
    is_active: bool = True
```

Alembic migration to create the table.

**Accept:**
- Migration runs up/down.
- Model has FK to users, nullable for built-in profiles.
- `strategy_params` is a JSON column.

---

### Card 4.4 — Profiles CRUD endpoints + seed data

**Who:** J3
**Label:** `profiles`
**Depends on:** Card 4.3

Endpoints:

| Method | Path | Who can call |
|--------|------|-------------|
| `GET` | `/api/v1/profiles` | Any authenticated user |
| `GET` | `/api/v1/profiles/{id}` | Any authenticated user |
| `POST` | `/api/v1/profiles` | Admin (system) or user (private) |
| `PUT` | `/api/v1/profiles/{id}` | Admin or owner |
| `DELETE` | `/api/v1/profiles/{id}` | Admin or owner (built-in profiles cannot be deleted) |
| `GET` | `/api/v1/profiles/builtin` | Any authenticated user — list only built-in profiles |

Seed script: create 3 built-in profiles during `scripts/seed.py`:

- `"High Privacy"` → `high_privacy`
- `"Balanced"` → `balanced`
- `"High Utility"` → `high_utility`

Each level maps to strategy params via hardcoded constants in `app/services/profiles/levels.py` (TL writes these in Sprint 5).

**Accept:**
- Full CRUD works.
- Only admins create system profiles.
- Users can't delete built-in profiles.
- Seed data exists after running `python scripts/seed.py`.

---

## Sprint 5 — Formats Done + Profiles Engine (Sep 21 – Oct 2)

### Card 5.1 — SQLite edge cases + finish SQL format

**Who:** J1
**Label:** `format`
**Depends on:** Card 4.1

- Empty `.sqlite` file (no tables): clear error message
- `.sqlite` with 50+ tables: pick first non-`sqlite_sequence` table, warn about skipped tables
- Tables with foreign keys: preserve relationships in metadata, error on circular FK chains
- Test all SQLite fixtures in `tests/fixtures/`

**Accept:**
- SQL formats are stable and merged.
- All edge cases handled.

---

### Card 5.2 — Final Formats polish + existing tests pass

**Who:** J2
**Label:** `format`
**Depends on:** All Sprint 3-4 format cards

- Run full test suite: `pytest tests/` — fix all failures
- Verify CI pipeline runs the round-trip matrix (Card 4.2)
- Check `git grep file_path` — zero remaining references
- Verify download endpoint `?format=` parameter works for all 5 formats
- Update API docs / OpenAPI schema

**Accept:**
- `pytest tests/` passes.
- Format cards 1.1–5.1 are all closed.
- Data Formats initiative is **code-complete**.

---

### Card 5.3 — Slider level definitions (hardcoded)

**Who:** TL
**Label:** `profiles`
**Depends on:** Card 4.4 (seed data exists)

Write `app/services/profiles/levels.py` with hardcoded parameter mappings:

```python
# Each level defines per-strategy parameters.
# These are the defaults — the user can override any value in the review step.

LEVEL_PARAMS = {
    PrivacyLevel.HIGH_PRIVACY: {
        "proportional": {"alpha": 0.9},
        "structure_aware": {"p": 0.9, "q": 0.1},
        "k_anonymity": {"k": 10},
        "differential_privacy": {"epsilon": 0.1},
    },
    PrivacyLevel.BALANCED: {
        "proportional": {"alpha": 0.6},
        "structure_aware": {"p": 0.6, "q": 0.4},
        "k_anonymity": {"k": 5},
        "differential_privacy": {"epsilon": 1.0},
    },
    PrivacyLevel.HIGH_UTILITY: {
        "proportional": {"alpha": 0.3},
        "structure_aware": {"p": 0.3, "q": 0.7},
        "k_anonymity": {"k": 2},
        "differential_privacy": {"epsilon": 5.0},
    },
}
```

This is a constant dict — no DB reads, no caching, no config. 3 levels × 4 strategies = 12 values.

**Accept:**
- `app.services.profiles.levels.LEVEL_PARAMS` is importable and contains the 3 levels.
- TL signs off on the parameter values (these directly impact privacy/utility trade-off).

---

### Card 5.4 — Heuristic recommendation engine

**Who:** TL
**Label:** `profiles`
**Depends on:** Card 5.3 (level definitions), Card 2.3 (schema inference output)

Write `app/services/profiles/heuristics.py`:

```python
# Rule-based column role detection
# Input: column name + dtype + sample values (optional)
# Output: recommended strategy + confidence score

RULES = [
    # (pattern, dtype, strategy)
    (r"(?i)^(email|e-?mail)$", "string", "structure_aware"),
    (r"(?i).*@.*\..*", "string", "structure_aware"),  # looks like email
    (r"(?i)^(phone|telefone|celular|mobile|cell|phone_number|telephone)", "string", "structure_aware"),
    (r"(?i)^(name|nome|full_name|nome_completo|first_name|last_name)", "string", "structure_aware"),
    (r"(?i)^(address|endereco|street|rua|logradouro)", "string", "structure_aware"),
    (r"(?i)^(ssn|cpf|passport|rg|identity|id_number)", "string", "proportional"),
    (r"(?i)^(id|identifier|codigo|code)", "string", "proportional"),
    (r"(?i)^(zip|cep|postal_code|postcode)", "string", "proportional"),
    (r"(?i)^(age|idade)", "numeric", "k_anonymity"),
    (r"(?i)^(salary|salario|income|renda)", "numeric", "differential_privacy"),
    # ... more patterns
]
```

The engine:

1. Takes a list of `{column_name, dtype, null_count}` (from FormatReader)
2. For each column, runs through rules in priority order → picks first match
3. For matched columns: returns `{column, strategy, confidence: "high"|"medium"|"low"}`
4. For unmatched columns (user-selected but no rule matches): returns `{column, strategy: None, reason: "No matching pattern"}`
5. Strategy → parameters comes from the selected level (Card 5.3)

**Accept:**
- Engine produces recommendations for known column names.
- Unknown column names return `strategy: None`.
- Integration with review step is NOT needed yet — just the pure function.

---

## Sprint 6 — Profiles: Recommendation + Review + Column Selection (Oct 5 – Oct 16)

### Card 6.1 — Recommendation API endpoint

**Who:** J3
**Label:** `profiles`
**Depends on:** Card 5.4 (heuristic engine), Card 2.3 (schema inference from canonical)

New endpoint:

```
POST /api/v1/datasets/{id}/recommend
  Body: { columns: ["col1", "col2"], profile_id: 123 }
  Response: {
    recommendations: [
      { column: "email", suggested_strategy: "structure_aware", confidence: "high" },
      { column: "age", suggested_strategy: "k_anonymity", confidence: "high", params: {k: 5} },
      { column: "unknown_col", suggested_strategy: null, confidence: null, reason: "No matching pattern" },
    ]
  }
```

Behind the scenes:
1. Read canonical Parquet to get schema + sample data
2. Match user-selected columns against heuristic rules
3. Map matched strategies to parameters from the selected profile's level
4. Return recommendations

**Accept:**
- Endpoint returns correct recommendations for known column roles.
- Unknown columns return `strategy: null` with a reason.
- Does NOT execute any anonymization — purely advisory.

---

### Card 6.2 — Review step (frontend contract)

**Who:** J3
**Label:** `profiles`
**Depends on:** Card 6.1

Create the "review and confirm" flow:

```
POST /api/v1/datasets/{id}/anonymize-with-profile
  Body: {
    columns: ["email", "age"],
    profile_id: 123,
    overrides: { "email": { strategy: "proportional", params: {"alpha": 0.5} } }
  }
```

This endpoint:
1. Calls the recommendation engine
2. Applies any user overrides from `overrides` dict
3. Validates the final config (same as existing `validate_config()`)
4. If all columns have strategies assigned → proceed to submit anonymization
5. If any columns still have `strategy: null` → return error with list of unmatched columns

The overrides let the user tweak the recommendation before submitting. Users can also ignore the recommendation entirely and pick their own strategy/params.

**Accept:**
- Users can accept all recommendations and submit.
- Users can override individual column strategies.
- Users must explicitly assign a strategy to every selected column — unmatched columns block submission.
- Response includes the final config for audit logging.

---

### Card 6.3 — Slider UI logic (server-side)

**Who:** J1
**Label:** `profiles`
**Depends on:** Card 5.3 (level definitions)

The frontend needs to know what changes when the user moves the slider:

```
GET /api/v1/profiles/{id}/preview
  Response: {
    level: "balanced",
    strategy_params: {
      "proportional": {"alpha": 0.6},
      "structure_aware": {"p": 0.6, "q": 0.4},
      ...
    }
  }
```

And when the user selects a different level:

```
GET /api/v1/profiles/levels
  Response: [
    { level: "high_privacy", label: "High Privacy", description: "Strongest protection, lowest utility" },
    { level: "balanced", label: "Balanced", description: "Moderate protection and utility" },
    { level: "high_utility", label: "High Utility", description: "Maximum data usefulness" },
  ]
```

These are static reads from `LEVEL_PARAMS` — no DB queries.

**Accept:**
- API returns the correct level definitions with labels and descriptions.
- Strategy params per level are inspectable.
- No auth required to read levels (public constants).

---

### Card 6.4 — Expert mode API

**Who:** J2
**Label:** `profiles`
**Depends on:** Card 6.1

Allow advanced users to bypass the slider entirely:

```
POST /api/v1/profiles/expert
  Body: {
    name: "My Strict Config",
    strategy_params: {
      "proportional": {"alpha": 0.95},
      "k_anonymity": {"k": 15},
    }
  }
  Response: { profile_id: 456 }
```

The expert profile is saved as a user-owned `PrivacyProfile` with `is_builtin: false`. Users can:

- List their expert profiles
- Apply an expert profile to a dataset (same flow as built-in, but skips the slider)
- Edit/delete their expert profiles

**Accept:**
- Expert profiles are saved per-user.
- Can be applied to datasets with one API call.
- Listing profiles returns both built-in and user's expert profiles.

---

## Sprint 7 — Profiles: Integration + Blocking (Oct 19 – Oct 30)

### Card 7.1 — Integration: profile → anonymization pipeline

**Who:** J1
**Label:** `profiles`
**Depends on:** Card 6.2 (review step), Card 2.1 (pipeline rewrite)

Wire the profile-based flow into the existing anonymization pipeline:

1. User selects columns + profile (with overrides) → creates a `MaskingConfig`
2. Call existing `submit_anonymization()` with the final config
3. Store `profile_id` and `applied_overrides` in `BackgroundTask.meta_data` for audit

The anonymization pipeline itself doesn't change — it already takes `method` + `params`. We're just building the config from a profile instead of requiring the user to specify it manually.

**Accept:**
- Profile-based anonymization produces identical results to manually specifying the same params.
- `BackgroundTask.meta_data` contains `profile_id` if a profile was used.

---

### Card 7.2 — Block-on-unmatched UX

**Who:** J2
**Label:** `profiles`
**Depends on:** Card 6.2

When a user selects columns for anonymization and some don't match any heuristic rule:

1. Return the list of unmatched columns with reasons
2. The user MUST assign a strategy to each unmatched column (or deselect it) before proceeding
3. Provide the full list of available strategies + parameter schemas for manual assignment

Implement `GET /api/v1/strategies` that returns available strategies with their params schemas (already exists as `GET /api/v1/anonymization/algorithms` — may reuse or extend).

**Accept:**
- Unmatched columns block anonymization until resolved.
- Error response includes actionable next steps (which strategies are available).
- Frontend can display the strategy dropdown for each unmatched column.

---

### Card 7.3 — User private profiles

**Who:** J3
**Label:** `profiles`
**Depends on:** Card 4.4 (CRUD exists)

Extend the CRUD:

- User can mark a profile as `default` (applied automatically when they start a new anonymization)
- User can duplicate a built-in profile and modify the params (starts as a private copy)
- Profile listing returns built-in + user's own profiles, sorted by `is_builtin` then `name`

**Accept:**
- Full private profile lifecycle works.
- `default_profile_id` is returned in user profile response so the API consumer can auto-select it.

---

### Card 7.4 — Audit snapshot on anonymization

**Who:** J1
**Label:** `profiles`
**Depends on:** Card 7.1

When anonymization runs with a profile, snapshot the applied config in the audit log:

```
AuditLog(
    action = "ANONYMIZATION",
    dataset_id = dataset_id,
    details = {
        "profile_id": 123,
        "profile_name": "Balanced",
        "overrides": {"email": {"strategy": "proportional", "params": {"alpha": 0.5}}},
        "final_config": {
            "email": {"method": "proportional", "params": {"alpha": 0.5}},
            "age": {"method": "k_anonymity", "params": {"k": 5}},
        }
    }
)
```

The snapshot is stored once when the job starts. Future profile changes don't retroactively affect past anonymizations.

**Accept:**
- Each anonymization job has an audit log entry with the full config snapshot.
- The snapshot is readable from the dataset history page (frontend endpoint).

---

## Sprint 8 — Profiles Hardening (Nov 2 – Nov 13)

### Card 8.1 — Permission model hardening

**Who:** J2
**Label:** `profiles`
**Depends on:** Card 4.5

- Admin-only endpoints use `@require_admin` decorator (check existing pattern in `app/api/v1/dependencies/permissions.py`)
- User profiles are scoped: `GET /api/v1/profiles/me` returns only the current user's profiles
- Admin can view/edit/delete ANY profile
- Built-in profiles cannot be deleted or renamed (check on `DELETE` and `PUT`)
- Deleting a profile referenced by past anonymizations is allowed (the snapshot already captures the config)

**Accept:**
- Permission tests pass (test admin can do everything, test user cannot edit another user's profile, test built-in profiles cannot be deleted).

---

### Card 8.2 — Edge case pass: profiles

**Who:** J3
**Label:** `profiles`
**Depends on:** Card 6.1, 6.2, 7.1, 7.2, 7.4

Test and fix:

- What happens if a profile has a strategy + params that don't match the dataset columns? (e.g. profile has DP params but user selects only categorical columns)
- What happens if the slider level is changed after recommendations are shown? (UI concern, but the recommendation endpoint should re-apply the new level)
- What if a user deletes a profile they're currently using in an active anonymization? (profile is already snapshotted — no impact)
- What if no built-in profiles exist? (shouldn't happen with seed data, but handle gracefully)
- Upload → change profile → upload again → verify both anonymizations have correct audit snapshots

**Accept:**
- All edge cases handled without 500 errors.
- Clear error messages for invalid combinations.

---

### Card 8.3 — Performance check: recommendation engine with large datasets

**Who:** J1
**Label:** `profiles`
**Depends on:** Card 5.4

- Test recommendation endpoint with a dataset with 200+ columns (slow pattern matching?)
- Test recommendation endpoint with a dataset with strange column names (unicode, emoji, very long names)
- The heuristic engine runs rules in priority order — verify it doesn't O(n²) on large schemas
- Profile CRUD performance: verify listing 50+ user profiles is fast enough

**Accept:**
- Recommendation endpoint responds in < 1 second for 200+ columns.
- No N+1 queries in profile listing.

---

### Card 8.4 — Documentation

**Who:** J2
**Label:** `profiles`
**Depends on:** Card 8.1

Write `docs/privacy-profiles.md`:

- What profiles are and how they work
- How the heuristic engine assigns strategies to columns
- How to add new heuristic rules
- How slider levels map to strategy parameters
- How to customize the built-in level definitions
- Audit snapshot format

**Accept:**
- Document reviewed and approved by TL.

---

## Sprint 9 — Integration + Buffer (Nov 16 – Nov 27)

### Card 9.1 — Full-stack integration test

**Who:** J1 + J2 + J3
**Label:** `pipeline` + `profiles`
**Depends on:** All format cards, all profile cards

End-to-end scenarios:

1. Upload CSV → anonymize with High Privacy profile on email column → download as Excel → verify email is masked
2. Upload JSON → review recommendations → override one column → submit → download as Parquet → verify override was applied
3. Upload SQLite → select columns → expert profile → anonymize → download as CSV → verify correct
4. Upload Excel → change slider to High Utility → verify params are less aggressive → submit → verify audit snapshot contains profile_id

**Accept:**
- All 4 scenarios pass.
- Frontend team can run integration tests against the API.

---

### Card 9.2 — API documentation / OpenAPI update

**Who:** J3
**Label:** `pipeline` + `profiles`
**Depends on:** Card 9.1

- All new endpoints documented with proper examples
- `?format=` parameter documented on download endpoint
- Profile/recommendation endpoints have request/response examples
- Deprecated CSV-only endpoints annotated with `deprecated: true` if applicable

**Accept:**
- Frontend team can implement against the OpenAPI spec without asking questions.

---

### Card 9.3 — Bug buffer

**Who:** All
**Label:** `pipeline` + `profiles`
**Depends on:** Card 9.1

Fix bugs found during integration testing. No new features.

**Accept:**
- Bug list is empty.
- TL signs off on both initiatives.

---

## Summary timing

| Sprint | Dates | Formats | Profiles | TL |
|--------|-------|---------|----------|-----|
| 1 | Jul 27–Aug 7 | 5 cards (1 TL, 3 juniors) | — | Interface + migration |
| 2 | Aug 10–21 | 4 cards (1 TL, 3 juniors) | — | Pipeline core + two-phase split |
| 3 | Aug 24–Sep 4 | 3 cards (3 juniors) | — | Review only |
| 4 | Sep 7–18 | 2 cards (TL + 2 juniors) | 2 cards (J3) | SQLite core |
| 5 | Sep 21–Oct 2 | 2 cards (J1+J2) | 2 cards (TL) | Heuristic engine |
| 6 | Oct 5–16 | — | 4 cards (3 juniors) | Review |
| 7 | Oct 19–30 | — | 4 cards (3 juniors) | Review |
| 8 | Nov 2–13 | — | 4 cards (3 juniors) | Review |
| 9 | Nov 16–27 | — | 3 cards (all) | Sign-off |

Total: **19 format cards** + **16 profile cards** = **35 cards** over 9 sprints.
