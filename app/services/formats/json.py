import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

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
    "Nested objects beyond the first level are not supported. "
    "Please flatten your JSON structure before uploading."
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
    if header.startswith(b"{"):
        return True
    return False


def _process_nested_objects(df: pl.DataFrame) -> pl.DataFrame:
    """
    Flattens 1-level nested struct columns and raises MalformedDatasetException
    if deeper nesting (>1 level or nested struct lists) is detected.
    Handles field name collisions gracefully.
    """
    if df.is_empty() or not df.columns:
        return df

    struct_cols: list[str] = []
    for col, dtype in df.schema.items():
        if isinstance(dtype, pl.List):
            if isinstance(dtype.inner, pl.Struct):
                raise MalformedDatasetException(_NESTED_OBJECT_TOO_DEEP_MESSAGE)

        elif isinstance(dtype, pl.Struct):
            struct_cols.append(col)
            for field in dtype.fields:
                if isinstance(field.dtype, (pl.Struct, pl.List, pl.Object)):
                    raise MalformedDatasetException(_NESTED_OBJECT_TOO_DEEP_MESSAGE)

    if not struct_cols:
        return df

    existing_cols = set(df.columns)
    rename_exprs = []

    for col in struct_cols:
        other_cols = existing_cols - {col}
        struct_fields = [f.name for f in df.schema[col].fields]
        if any(f in other_cols for f in struct_fields):
            new_field_names = [f if f not in other_cols else f"{col}_{f}" for f in struct_fields]
            rename_exprs.append(pl.col(col).struct.rename_fields(new_field_names))

    if rename_exprs:
        df = df.with_columns(rename_exprs)

    try:
        return df.unnest(struct_cols)
    except pl.exceptions.PolarsError as e:
        raise MalformedDatasetException(_NESTED_OBJECT_TOO_DEEP_MESSAGE) from e


@register_reader(Format.JSON)
class FormatReaderJson(FormatReader):
    def read(self, source: Source, **options: Any) -> pl.DataFrame:
        try:
            # Check for empty stream/file content
            peek_data = _peek(source, 64).lstrip(b"\xef\xbb\xbf").strip() if not isinstance(source, (str, Path)) else None
            if peek_data == b"" or peek_data == b"[]":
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
                df = pl.read_json(source, **options)
        except (pl.exceptions.PolarsError, ValueError) as e:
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

    def _read_ndjson_batches_stream(
        self, source: Source, batch_size: int, **options: Any
    ) -> Iterator[pl.DataFrame]:
        lines_batch: list[bytes] = []

        if isinstance(source, io.TextIOBase):
            file_obj = source
        elif isinstance(source, (io.RawIOBase, io.BufferedIOBase)):
            file_obj = source
        else:
            file_obj = source

        for line in file_obj:
            if isinstance(line, str):
                line_bytes = line.encode("utf-8")
            else:
                line_bytes = line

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

    def write(self, df: pl.DataFrame, destination: Source, **options: Any) -> None:
        line_delimited = options.pop("line_delimited", False)
        dest_name = _source_name(destination)

        if line_delimited or (dest_name and dest_name.lower().endswith(".ndjson")):
            df.write_ndjson(destination, **options)
        else:
            df.write_json(destination, **options)

    def write_batch(self, df: pl.DataFrame, destination: Source, *, is_first_batch: bool) -> None:
        df.write_ndjson(destination)
