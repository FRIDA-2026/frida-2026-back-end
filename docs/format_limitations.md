# Known Format Conversion & Round-Trip Limitations

This document records the technical trade-offs and known format limitations when converting datasets between formats in the FRIDA backend pipeline:

$$\text{Upload (CSV / XLSX / JSON / Parquet / SQLite)} \rightarrow \text{Canonical Parquet} \rightarrow \text{Anonymization} \rightarrow \text{Export Download}$$

---

## 1. CSV (`.csv`)
- **Type Loss**: CSV is a plain text format without native data type metadata. All values are read as strings unless schema inference or explicit casting is applied. Leading zeros in code strings (e.g. ZIP code `"00501"`) can be parsed as integers (`501`) unless string type inference is enforced (`infer_schema_length=0`).
- **Precision**: Floating-point values may undergo minor string serialization formatting variations.
- **Header Uniformity**: CSV files with ragged rows (inconsistent column counts across lines) are rejected with `MalformedDatasetException`.

---

## 2. Excel (`.xlsx`, `.xls`)
- **Strict Type Coercion**: Per business rules (`FormatReaderExcel._enforce_strict_types`), integer and float32 numbers are promoted to `Float64`, strings to `Utf8`, and pure `Date` values to `Datetime`.
- **Formulas**: Formula cells without pre-calculated cached values return `null` when parsed outside Excel; a warning is logged.
- **Merged Cells & Multiple Sheets**: Workbooks containing merged cells are rejected (`DatasetValidationException`). By default, the first worksheet is read unless `sheet_name` is explicitly passed.
- **Non-Streaming Exports**: Excel writers require full in-memory workbook construction before saving; incremental batch streaming (`write_batch`) is not supported and falls back to single-shot materialization.

---

## 3. JSON & Line-Delimited NDJSON (`.json`, `.ndjson`, `.jsonl`)
- **Nested Structures**: First-level nested JSON objects are unnested/flattened automatically. Nested objects deeper than 1 level or arrays of structs are rejected with `MalformedDatasetException`.
- **Date/Time Serialization**: `Date` and `Datetime` fields are exported as ISO-8601 formatted strings.
- **Schema Homogeneity**: Mixed JSON types across array elements are unified or rejected if incompatible.

---

## 4. SQLite (`.sqlite`, `.sqlite3`, `.db`)
- **Single-Table Convention**: By default, SQLite files are expected to contain exactly one user table. Workbooks/databases containing multiple user tables or 0 tables raise validation/malformed exceptions. Export writes to a default table named `"dataset"`.
- **Type Affinities**: SQLite uses dynamic typing and type affinities (`INTEGER`, `REAL`, `TEXT`, `BLOB`, `BOOLEAN`, `DATE`, `DATETIME`). Types are restored during read via PRAGMA table inspection.
- **Non-Streaming Exports**: SQLite database construction requires transaction finalization over a connection; incremental batch streaming falls back to single-shot materialization.

---

## 5. Parquet (`.parquet`)
- **Canonical Storage**: Parquet is the internal canonical format. It preserves rich data types 1:1 with zero information loss.
- **Seekable Source Requirement**: Parquet uses footer metadata (schema and row-group offsets at EOF), requiring random file access (`requires_seekable_source = True`).
- **Zero-Copy Download**: Downloading a dataset in Parquet format streams the canonical file directly (`_stream_file_chunks`), bypassing conversion overhead.
