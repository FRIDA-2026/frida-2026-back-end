import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import openpyxl
import polars as pl
from openpyxl.utils.exceptions import InvalidFileException

from app.core.config import settings
from app.core.exceptions import DatasetValidationException
from app.services.formats.base import (
    Format,
    FormatReader,
    FormatWriter,
    Source,
    register_reader,
    register_writer,
)

_PASSWORD_ERROR = (
    "Cannot read this Excel file. It may be password-protected, corrupted, or "
    "in an unsupported legacy format (.xls). Please upload an unprotected .xlsx file."
)
_MERGED_CELLS_ERROR = "Merged cells are not supported. Please unmerge all cells in the sheet and upload again."
_SHEET_NOT_FOUND_ERROR = "The specified sheet name '{sheet_name}' was not found in the workbook."


@register_reader(Format.XLSX)
@register_reader(Format.XLS)
class FormatReaderExcel(FormatReader):
    
    def _get_workbook_and_sheet(
        self, source: Source, sheet_name: str | None = None, read_only: bool = False
    ) -> tuple[openpyxl.Workbook, openpyxl.worksheet.worksheet.Worksheet]:
        try:
            wb = openpyxl.load_workbook(source, read_only=read_only, data_only=True)
        except (InvalidFileException, zipfile.BadZipFile, KeyError) as e:
            raise DatasetValidationException(_PASSWORD_ERROR) from e

        if sheet_name:
            if sheet_name not in wb.sheetnames:
                raise DatasetValidationException(_SHEET_NOT_FOUND_ERROR.format(sheet_name=sheet_name))
            ws = wb[sheet_name]
        else:
            # Strictly take the first sheet in the workbook
            ws = wb.worksheets[0]

        if ws.merged_cells.ranges:
            raise DatasetValidationException(_MERGED_CELLS_ERROR)

        return wb, ws

    def read(self, source: Source, *, sheet_name: str | None = None, **options: Any) -> pl.DataFrame:
        batches = list(self.read_batches(source, batch_size=None, sheet_name=sheet_name, **options))

        if not batches:
            return pl.DataFrame()
        if len(batches) == 1:
            return batches[0]

        return pl.concat(batches)

    def read_batches(
        self,
        source: Source,
        *,
        batch_size: int | None = settings.STREAM_BATCH_SIZE,
        sheet_name: str | None = None,
        **options: Any,
    ) -> Iterator[pl.DataFrame]:
        wb, ws = self._get_workbook_and_sheet(source, sheet_name=sheet_name, read_only=False)

        try:
            rows = ws.iter_rows(values_only=True)

            try:
                header = next(rows)
            except StopIteration:
                yield pl.DataFrame()
                return

            if not header or all(c is None for c in header):
                yield pl.DataFrame()
                return

            str_header = [str(c) if c is not None else f"Column_{i}" for i, c in enumerate(header)]

            batch: list[list[Any]] = []
            for row in rows:
                row_data = list(row)[: len(str_header)]
                if len(row_data) < len(str_header):
                    row_data += [None] * (len(str_header) - len(row_data))

                if all(c is None for c in row_data):
                    continue

                batch.append(row_data)

                if batch_size and len(batch) >= batch_size:
                    yield self._enforce_strict_types(pl.DataFrame(batch, schema=str_header, orient="row"))
                    batch = []

            if batch:
                yield self._enforce_strict_types(pl.DataFrame(batch, schema=str_header, orient="row"))

        finally:
            wb.close()

    def _enforce_strict_types(self, df: pl.DataFrame) -> pl.DataFrame:
        """
        Ensures the strict mapping required by the acceptance criteria:
        - ANY numeric type (int, float32, decimal) is cast to Float64
        - Strings (Object/Categorical) are cast to Utf8
        - Pure Date values are cast to Datetime
        """
        cast_exprs = []

        for col_name, dtype in df.schema.items():
            # 1. Capture ANY numeric type that is not Float64
            if dtype.is_numeric() and dtype != pl.Float64:
                cast_exprs.append(pl.col(col_name).cast(pl.Float64))

            # 2. Ensure Utf8 type (handles Object, Categorical, or the new Polars String)
            elif dtype in (pl.Categorical, pl.Object, getattr(pl, "String", None)):
                cast_exprs.append(pl.col(col_name).cast(pl.Utf8))

            # 3. Promote pl.Date to pl.Datetime
            elif dtype == pl.Date:
                cast_exprs.append(pl.col(col_name).cast(pl.Datetime))

        if cast_exprs:
            return df.with_columns(cast_exprs)
        return df


@register_writer(Format.XLSX)
class FormatWriterExcel(FormatWriter):
    def write(self, df: pl.DataFrame, destination: Source, **options: Any) -> None:
        # Polars uses the 'worksheet' argument to name the sheet.
        # We take it from 'options' (if the service provides it) or fall back to the default.
        worksheet_name = options.pop("sheet_name", "Sheet1")
        df.write_excel(destination, worksheet=worksheet_name, **options)