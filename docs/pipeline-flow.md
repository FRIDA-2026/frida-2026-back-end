# Current Anonymization Pipeline Flow

This document traces the current end-to-end anonymization pipeline, from file upload to certificate generation. It explicitly highlights structural dependencies on the CSV format (`[CSV-DEPENDENCY]`) to map the refactoring targets required for the upcoming Canonical Ingestion Pipeline.

## 1. Pipeline Steps

### 1.1. Upload Request (API Layer)
- **File:** `app/api/v1/routes/anonymization.py`
- **Methods:** `anonymize_proportional()`, `anonymize_structure_aware()`, `anonymize_k_anonymity()`, `anonymize_differential_privacy()`.
- **Action:** The client submits a `multipart/form-data` request containing the `UploadFile` and strategy-specific configurations. 
- **[CSV-DEPENDENCY]:** The route definitions, docstrings, and OpenAPI summaries explicitly document the expectation of a CSV file upload.
- **Transition:** Once the payload is validated at the HTTP level, the router injects the `AnonymizationService` and delegates execution by calling `service.submit_anonymization(...)`, shifting the flow from the API layer to the Service layer.

### 1.2. Pre-processing & Dispatch (Service Layer)
- **File:** `app/services/anonymization.py`
- **Method:** `AnonymizationService.submit_anonymization()`
- **Action:** Orchestrates the preparation phase before handing off to Celery workers.
  1. Validates dataset ownership and algorithm parameters via `AnonymizationService.validate_config()`.
  2. **[CSV-DEPENDENCY]:** Calls the `AnonymizationService._validate_csv_file()` method, which enforces a strict `.csv` file extension check (`filename.lower().endswith(".csv")`). This is a hard blocker for multi-format ingestion.
  3. Generates a one-time AESGCM key and securely streams the uploaded file to disk as an encrypted `.enc` temporary file via `AnonymizationService._save_temp_file()`.
  4. Persists a `BackgroundTask` row with a `PENDING` status to track the async job progress.
  5. Updates the `Dataset` status to `PROCESSING` in the database.
- **Transition:** To hand off the heavy lifting, the service calls `_dispatch_chain()`. This method builds a Celery `chain` containing `process_dataset_task.s()` followed by `anonymize_and_persist_task.s()`, and applies it asynchronously. The application now yields control to the Celery broker, where the Validation Worker picks up the first task.

### 1.3. Validation Worker (Celery Chain [0])
- **File:** `app/tasks/dataset.py`
- **Methods:** `process_dataset_task()`, `_read_csv_strict()`
- **Action:** This is the first background task in the Celery chain. It validates the encrypted file without fully decrypting it to disk.
  1. Retrieves the encryption key from Redis (`get_key_sync`).
  2. Opens the encrypted `.enc` file and wraps it in a memory-only `DecryptedReader` stream.
  3. **[CSV-DEPENDENCY]:** Calls the `_read_csv_strict()` helper, which strictly invokes `polars.read_csv(..., n_rows=1)` to read the header and validate that the structure is a well-formed CSV. 
  4. **[CSV-DEPENDENCY]:** If parsing fails, it raises a `MalformedDatasetException` with a hardcoded message stating the file is not a valid CSV.
  5. Extracts the column names from the header.
- **Transition:** Because this task is the first link in a Celery chain, it does not write to the database yet. Instead, it returns a metadata dictionary (including the `encryption_token` and `file_size_mb`). Celery automatically pipes this return value as the first argument (`process_result`) into the next task in the queue: the Execution Worker.

### 1.4. Execution Worker (Celery Chain [1])
- **File:** `app/tasks/dataset.py`
- **Methods:** `anonymize_and_persist_task()`, `_iter_decrypted_batches()`, `_stream_masked_batches_to_csv()`, `_build_output_path()`
- **Action:** This is the core worker that applies the anonymization strategy and persists the secure artifact. The execution branches into streaming or eager loading depending on the dataset size and strategy requirements.
  1. Receives the `process_result` dictionary from the previous task.
  2. Identifies if the strategy requires memory-bound processing (e.g., `k_anonymity`).
  3. Branch 1: Eager processing (loads the entire decrypted stream into memory).
     - **[CSV-DEPENDENCY]:** Uses `_read_csv_strict()` (`polars.read_csv`) to parse the file.
  4. Branch 2: Streaming processing (one-pass or two-pass for large files).
     - **[CSV-DEPENDENCY]:** Relies heavily on `_iter_decrypted_batches()`, which strictly uses Python's built-in `csv.reader` to yield row batches.
  5. Applies the masking transformations (e.g., via `_apply_masking_streaming` or `_apply_dataset_streaming`).
  6. **[CSV-DEPENDENCY]:** Writes the masked data back to disk. Helper functions (`_stream_masked_batches_to_csv`, `_apply_masking_columnwise`, `_apply_masking_eager`) all explicitly call `polars.DataFrame.write_csv()`.
  7. **[CSV-DEPENDENCY]:** The `_build_output_path()` function hardcodes the `.csv` extension for the generated output file.
  8. Safely removes the temporary `.enc` file, updates the database `file_path`, and marks the `BackgroundTask` as `SUCCESS`.
- **Transition:** With the secure file persisted and the database transactions committed, the execution worker synchronously triggers the final step by directly calling the `generate_certificate_for_dataset(dataset_id)` function.

### 1.5. Certification & Finalization (Celery & Services)
- **File:** `app/tasks/certificate.py`
- **Methods:** `generate_certificate_for_dataset()`, `_issue_certificate()`, `_dispatch_certificate_email()`
- **Action:** Executed immediately after the dataset is successfully anonymized and persisted.
  1. The `generate_certificate_for_dataset()` function acts as a safety wrapper (using `try/except`) to ensure that a certification failure does not roll back or crash the already completed anonymization.
  2. Creates a short-lived asynchronous loop (`asyncio.run`) and database engine to call `CertificateService.generate_anonymization_certificate()`.
  3. The service computes a SHA-256 hash of the generated file. **[CSV-DEPENDENCY]:** While this hashing method is format-agnostic, it currently computes the hash over the hardcoded CSV file outputted by the execution worker.
  4. Renders a PDF certificate containing the hash, algorithm used, and timestamp, persisting its path to the database.
- **Transition:** Once the certificate is saved, the service calls `_dispatch_certificate_email()`. To avoid holding up the worker with SMTP network I/O, this method uses `.apply_async()` to push a `send_certificate_email_task` into the `notifications` Celery queue, concluding the backend pipeline.

---

## 2. Refactoring Targets (TL Review)

Based on the architectural roadmap, the current pipeline must be refactored to eliminate the `[CSV-DEPENDENCY]` bottlenecks and introduce the Canonical Ingestion Pipeline and the Collaborative Hub. Below is the proposed approach for each identified target:

### 2.1. Ingestion & Format Detection
- **Current Bottleneck:** `AnonymizationService._validate_csv_file()` strictly blocks non-CSV files.
- **Refactoring Target:** Replace this validation with a `Format detector`. The detector will inspect extensions and file signatures to route the file to a `Parser registry` capable of handling CSV, Excel, JSON, SQL Dumps, and Parquet.

### 2.2. Canonical Data Representation
- **Current Bottleneck:** The workers (`tasks/dataset.py`) parse the file using `csv.reader` and `polars.read_csv()` directly.
- **Refactoring Target:** The workers should stop dealing with raw file streams directly. The `Parser registry` must abstract the input, converting any uploaded format into a canonical `Polars DataFrame` before any masking strategy is applied. 

### 2.3. Canonical Persistence (Parquet Writer)
- **Current Bottleneck:** Masking outputs are written using `write_csv()`, and `_build_output_path()` hardcodes the `.csv` extension.
- **Refactoring Target:** Replace the CSV writers with a `Parquet writer`. All anonymized data must be stored in the canonical `Parquet` format. The platform will later use an Exporter registry to convert this canonical Parquet into CSV, Excel, JSON, etc., upon user export requests.

### 2.4. Strategy Routing & Peer Delegation (Looking Ahead)
- **Current Bottleneck:** `anonymize_and_persist_task` processes everything synchronously within the Hub's backend.
- **Refactoring Target:** The execution worker will evolve into a `Strategy Router`. It will classify operations: global operations (k-anonymity, DP) will run on the Hub over the full dataset, while local operations (proportional, masking) will be split into batches and dispatched as plaintext over TLS to the `Peer Pool`.