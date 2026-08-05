import csv
import io
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import polars as pl

from app.core.config import settings
from app.core.exceptions import MalformedDatasetException
from app.services.formats.base import Format, FormatReader, FormatWriter, Source, register_reader, register_writer

_MALFORMED_CSV_MESSAGE = (
    "The file is not a valid, consistent CSV: some rows have a different "
    "number of columns than the header. Please re-export the file with a "
    "fixed schema (same columns and order on every row)."
)


@register_reader(Format.CSV)
class FormatReaderCsv(FormatReader):
    def read(self, source: Source, **options: Any) -> pl.DataFrame:
        try:
            return pl.read_csv(source, **options)
        except pl.exceptions.PolarsError as e:
            raise MalformedDatasetException(_MALFORMED_CSV_MESSAGE) from e

    def read_batches(
        self, source: Source, *, batch_size: int = settings.STREAM_BATCH_SIZE, **options: Any
    ) -> Iterator[pl.DataFrame]:
        if isinstance(source, (str, Path)):
            # Seekable path: use fast Polars lazy scanner.
            try:
                yield from pl.scan_csv(source, **options).collect_batches(chunk_size=batch_size)
            except pl.exceptions.PolarsError as e:
                raise MalformedDatasetException(_MALFORMED_CSV_MESSAGE) from e
        else:
            # Non-seekable stream: parse with csv.reader.
            yield from self._read_batches_stream(source, batch_size)

    # ── non-seekable fallback ──────────────────────────────────────

    @staticmethod
    def _read_batches_stream(source: Source, batch_size: int) -> Iterator[pl.DataFrame]:
        """csv.reader path for non-seekable sources (decrypted streams)."""
        text = source if isinstance(source, io.TextIOBase) else io.TextIOWrapper(source, encoding="utf-8", newline="")
        reader = csv.reader(text)
        try:
            header = next(reader)
        except StopIteration:
            raise MalformedDatasetException(_MALFORMED_CSV_MESSAGE) from None
        schema = dict.fromkeys(header, pl.Utf8)
        batch: list[list[str]] = []
        for line_no, row in enumerate(reader, start=2):
            if len(row) != len(header):
                raise MalformedDatasetException(
                    f"Row {line_no} has {len(row)} columns, expected {len(header)}. "
                    "The file is not a valid, consistent CSV."
                )
            batch.append(row)
            if len(batch) >= batch_size:
                yield pl.DataFrame(batch, schema=schema, orient="row")
                batch = []
        if batch:
            yield pl.DataFrame(batch, schema=schema, orient="row")
        else:
            # Header-only file: yield an empty DataFrame carrying the schema
            # so callers can extract column names.
            yield pl.DataFrame(schema=schema)


@register_writer(Format.CSV)
class FormatWriterCsv(FormatWriter):
    media_type = "text/csv"

    def write(self, df: pl.DataFrame, destination: Source, **options: Any) -> None:
        df.write_csv(destination, **options)

    def write_batch(self, df: pl.DataFrame, destination: Source, *, is_first_batch: bool) -> None:
        df.write_csv(destination, include_header=is_first_batch)
