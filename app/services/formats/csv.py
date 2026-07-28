from collections.abc import Iterator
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
        except pl.exceptions.ComputeError as e:
            raise MalformedDatasetException(_MALFORMED_CSV_MESSAGE) from e

    def read_batches(
        self, source: Source, *, batch_size: int = settings.STREAM_BATCH_SIZE, **options: Any
    ) -> Iterator[pl.DataFrame]:
        try:
            yield from pl.scan_csv(source, **options).collect_batches(chunk_size=batch_size)
        except pl.exceptions.ComputeError as e:
            raise MalformedDatasetException(_MALFORMED_CSV_MESSAGE) from e


@register_writer(Format.CSV)
class FormatWriterCsv(FormatWriter):
    def write(self, df: pl.DataFrame, destination: Source, **options: Any) -> None:
        df.write_csv(destination, **options)
