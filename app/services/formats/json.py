import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

import polars as pl

from app.core.config import settings
from app.core.exceptions import MalformedDatasetException
from app.services.formats.base import (
    Format,
    FormatReader,
    FormatWriter,
    Source,
    _peek,
    _source_name,
    register_reader,
    register_writer,
)

_MALFORMED_JSON_MESSAGE = (
    "The file is not a valid JSON dataset. Please ensure it contains a valid "
    "JSON array of objects or line-delimited JSON (NDJSON) with consistent schema."
)
_NESTED_OBJECT_TOO_DEEP_MESSAGE = (
    "Nested objects beyond the first level are not supported. Please flatten your JSON structure before uploading."
)


def _is_ndjson_source(source: Source) -> bool:
    """Auto-detect line-delimited NDJSON vs JSON array-of-objects."""
    name = _source_name(source)
    if name and name.lower().endswith((".ndjson", ".jsonl")):
        return True

    try:
        header = _peek(source, 256).lstrip(b"\xef\xbb\xbf").strip()
    except Exception:
        return False

    if not header:
        return False

    # First non-whitespace token: '{' indicates NDJSON object per line, '[' indicates array
    return header.startswith(b"{")


def _validate_no_deep_nesting(df: pl.DataFrame) -> list[str]:
    """Finds 1-level struct columns and validates no deeper nesting exists."""
    struct_cols: list[str] = []
    for col, dtype in df.schema.items():
        if isinstance(dtype, pl.List) and isinstance(dtype.inner, pl.Struct):
            raise MalformedDatasetException(_NESTED_OBJECT_TOO_DEEP_MESSAGE)

        if isinstance(dtype, pl.Struct):
            struct_cols.append(col)
            for field in dtype.fields:
                if isinstance(field.dtype, (pl.Struct, pl.List, pl.Object)):
                    raise MalformedDatasetException(_NESTED_OBJECT_TOO_DEEP_MESSAGE)

    return struct_cols


def _resolve_field_collisions(df: pl.DataFrame, struct_cols: list[str]) -> pl.DataFrame:
    """Renames struct fields that collide with root columns or sibling struct fields."""
    non_struct_cols = set(df.columns) - set(struct_cols)
    field_counts: dict[str, int] = {}
    for col in struct_cols:
        for field in df.schema[col].fields:
            field_counts[field.name] = field_counts.get(field.name, 0) + 1

    used_names = set(non_struct_cols)
    rename_exprs = []

    for col in struct_cols:
        struct_fields = [f.name for f in df.schema[col].fields]
        new_field_names = []
        col_modified = False
        for f in struct_fields:
            candidate = f"{col}_{f}" if (f in non_struct_cols or field_counts[f] > 1) else f
            if candidate != f:
                col_modified = True

            suffix = 1
            orig = candidate
            while candidate in used_names:
                candidate = f"{orig}_{suffix}"
                suffix += 1
                col_modified = True

            used_names.add(candidate)
            new_field_names.append(candidate)

        if col_modified:
            rename_exprs.append(pl.col(col).struct.rename_fields(new_field_names))

    return df.with_columns(rename_exprs) if rename_exprs else df


def _process_nested_objects(df: pl.DataFrame) -> pl.DataFrame:
    """
    Flattens 1-level nested struct columns and raises MalformedDatasetException
    if deeper nesting (>1 level or nested struct lists) is detected.
    Handles field name collisions gracefully.
    """
    if df.is_empty() or not df.columns:
        return df

    struct_cols = _validate_no_deep_nesting(df)
    if not struct_cols:
        return df

    df = _resolve_field_collisions(df, struct_cols)

    try:
        return df.unnest(struct_cols)
    except pl.exceptions.PolarsError as e:
        raise MalformedDatasetException(_NESTED_OBJECT_TOO_DEEP_MESSAGE) from e


@register_reader(Format.JSON)
class FormatReaderJson(FormatReader):
    requires_seekable_source: ClassVar[bool] = True

    def read(self, source: Source, **options: Any) -> pl.DataFrame:
        try:
            # Check for empty stream/file content
            peek_data = (
                _peek(source, 64).lstrip(b"\xef\xbb\xbf").strip() if not isinstance(source, (str, Path)) else None
            )
            if peek_data in (b"", b"[]"):
                return pl.DataFrame()
            if isinstance(source, (str, Path)) and Path(source).exists() and Path(source).stat().st_size == 0:
                return pl.DataFrame()
        except Exception:
            pass

        is_ndjson = _is_ndjson_source(source)

        try:
            if is_ndjson:
                df = pl.read_ndjson(source, **options)
            else:
                n_rows = options.pop("n_rows", None)
                df = pl.read_json(source, **options)
                if n_rows is not None and not df.is_empty():
                    df = df.slice(0, n_rows)
        except (pl.exceptions.PolarsError, ValueError, TypeError) as e:
            raise MalformedDatasetException(_MALFORMED_JSON_MESSAGE) from e

        return _process_nested_objects(df)

    def read_batches(
        self, source: Source, *, batch_size: int = settings.STREAM_BATCH_SIZE, **options: Any
    ) -> Iterator[pl.DataFrame]:
        is_ndjson = _is_ndjson_source(source)

        if is_ndjson:
            if isinstance(source, (str, Path)):
                try:
                    lazy = pl.scan_ndjson(source, **options)
                    yielded = False
                    for batch in lazy.collect_batches(chunk_size=batch_size):
                        yielded = True
                        yield _process_nested_objects(batch)
                    if not yielded:
                        yield pl.DataFrame(schema=lazy.collect_schema())
                except pl.exceptions.PolarsError as e:
                    raise MalformedDatasetException(_MALFORMED_JSON_MESSAGE) from e
            else:
                # Stream NDJSON line-by-line
                yield from self._read_ndjson_batches_stream(source, batch_size, **options)
        else:
            # JSON array of objects: materialize and slice into batches
            df = self.read(source, **options)
            if df.is_empty():
                yield df
            else:
                yield from df.iter_slices(batch_size)

    def _read_ndjson_batches_stream(self, source: Source, batch_size: int, **options: Any) -> Iterator[pl.DataFrame]:
        lines_batch: list[bytes] = []
        file_obj = source

        for line in file_obj:
            line_bytes = line.encode("utf-8") if isinstance(line, str) else line

            if not line_bytes.strip():
                continue

            lines_batch.append(line_bytes)
            if len(lines_batch) >= batch_size:
                batch_bytes = b"".join(lines_batch)
                try:
                    batch_df = pl.read_ndjson(io.BytesIO(batch_bytes), **options)
                except (pl.exceptions.PolarsError, ValueError) as e:
                    raise MalformedDatasetException(_MALFORMED_JSON_MESSAGE) from e

                yield _process_nested_objects(batch_df)
                lines_batch = []

        if lines_batch:
            batch_bytes = b"".join(lines_batch)
            try:
                batch_df = pl.read_ndjson(io.BytesIO(batch_bytes), **options)
            except (pl.exceptions.PolarsError, ValueError) as e:
                raise MalformedDatasetException(_MALFORMED_JSON_MESSAGE) from e

            yield _process_nested_objects(batch_df)


@register_writer(Format.JSON)
class FormatWriterJson(FormatWriter):
    media_type = "application/json"

    def __init__(self) -> None:
        self._has_written_items = False

    def write(self, df: pl.DataFrame, destination: Source, **options: Any) -> None:
        line_delimited = options.pop("line_delimited", False)
        dest_name = _source_name(destination)

        if line_delimited or (dest_name and dest_name.lower().endswith((".ndjson", ".jsonl"))):
            df.write_ndjson(destination, **options)
        else:
            df.write_json(destination, **options)

    def write_batch(self, df: pl.DataFrame, destination: Source, *, is_first_batch: bool) -> None:
        mode = "wb" if is_first_batch else "ab"
        dest_io = destination if hasattr(destination, "write") else open(destination, mode)  # noqa: SIM115
        try:
            if is_first_batch:
                self._has_written_items = False
                dest_io.write(b"[\n")

            if not df.is_empty():
                ndjson_buf = io.BytesIO()
                df.write_ndjson(ndjson_buf)
                lines = [line for line in ndjson_buf.getvalue().splitlines() if line.strip()]
                if lines:
                    if self._has_written_items:
                        dest_io.write(b",\n")
                    dest_io.write(b",\n".join(lines))
                    self._has_written_items = True
        finally:
            if not hasattr(destination, "write"):
                dest_io.close()

    def finish_stream(self, destination: Source) -> None:
        dest_io = destination if hasattr(destination, "write") else open(destination, "ab")  # noqa: SIM115
        try:
            dest_io.write(b"\n]")
        finally:
            if not hasattr(destination, "write"):
                dest_io.close()
