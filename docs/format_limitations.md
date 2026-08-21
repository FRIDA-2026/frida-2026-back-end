# Known Format Conversion & Round-Trip Limitations

This document records the technical trade-offs, resolved adapter improvements, and permanent format-level limitations when converting datasets in the FRIDA backend pipeline:

$$\text{Upload (CSV / XLSX / JSON / Parquet / SQLite)} \rightarrow \text{Canonical Parquet} \rightarrow \text{Anonymization} \rightarrow \text{Export Download}$$

---

## Format Limitations

### 1. JSON & NDJSON (`.json`, `.ndjson`)
- **IEEE 754 Float Restrictions (RFC 8259)**: Standard JSON specification forbids `NaN`, `Infinity`, and `-Infinity` as literal numeric values. They are coerced to `null` or string representations.
- **Nested Objects Flattening**: First-level nested JSON objects are flattened automatically. Structures with deeper nesting (>1 level) or complex struct arrays are rejected (`MalformedDatasetException`).

### 2. Parquet (`.parquet`)
- **Random Access Requirement (`requires_seekable_source = True`)**: Parquet stores schema and row-group offsets at EOF (end of file). It requires seekable file access and cannot be parsed from unbuffered stream inputs.
- **Zero-Copy Download**: Downloading in `.parquet` streams the canonical file directly (`_stream_file_chunks`), bypassing re-encoding overhead.

### 3. CSV (`.csv`)
- **Lack of Native Type Metadata**: CSV is a plain text format without embedded schema metadata; data types rely on schema inference or explicit type casting.
- **Ragged Row Rejection**: Inconsistent column counts across lines trigger `MalformedDatasetException`.

### 4. Excel (`.xlsx`, `.xls`)
- **Non-Streaming Materialization**: Excel files (openpyxl ZIP archives) require full in-memory workbook construction before saving; batch streaming falls back to single-shot materialization.
- **Un-cached Formulas**: Formula cells created by external scripts without pre-computed cached values return `null`.
- **Merged Cells**: Workbooks containing merged cells are rejected (`DatasetValidationException`) to maintain tabular integrity.

### 5. SQLite (`.sqlite`, `.sqlite3`, `.db`)
- **Single-Shot Materialization**: SQLite binary database files are page-structured B-trees and cannot be constructed by concatenating per-batch byte streams. `FormatWriterSqlite` relies on single-shot materialization (`conn.serialize()`), routing through `DatasetService.download_dataset`'s `NotImplementedError` fallback stream.
- **IEEE 754 NaN Coercion**: SQLite float handling coerces IEEE `NaN` values to `NULL` (Python `None`), whereas `inf` and `-inf` are preserved.
- **Table Selection**: Databases with multiple tables require specifying `options={"table_name": "target_table"}`; databases with exactly one table are ingested automatically.

---

## 0-Byte & Empty Dataset Ingestion
- Exporting 0-row DataFrames into formats without column header definitions or empty 0-byte file structures triggers `MalformedDatasetException` upon re-ingestion, as readers require at least a valid table schema or header definition.
