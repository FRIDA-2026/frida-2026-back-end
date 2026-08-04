from collections.abc import Iterator
from typing import Any

import polars as pl

from app.core.config import settings
from app.services.formats.base import Format, FormatReader, Source, register_reader


@register_reader(Format.PARQUET)
class FormatReaderParquet(FormatReader):
    def read(self, source: Source, **options: Any) -> pl.DataFrame:
        return pl.read_parquet(source, **options)

    def read_batches(
        self, source: Source, *, batch_size: int = settings.STREAM_BATCH_SIZE, **options: Any
    ) -> Iterator[pl.DataFrame]:
        lazy = pl.scan_parquet(source, **options)

        yielded = False
        for batch in lazy.collect_batches(chunk_size=batch_size):
            yielded = True
            yield batch

        if not yielded:
            # Empty file: collect_batches() yields nothing at all, but callers
            # (e.g. CSV export) still need a frame to pull the header/schema
            # from. Mirrors FormatReaderCsv's own empty-file handling.
            yield pl.DataFrame(schema=lazy.collect_schema())
