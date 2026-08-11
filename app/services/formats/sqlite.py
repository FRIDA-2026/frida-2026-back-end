import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import polars as pl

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


@register_reader(Format.SQLITE)
class FormatReaderSqlite(FormatReader):
    def read(self, source: Source, **options: Any) -> pl.DataFrame:
        batches = list(self.read_batches(source, batch_size=None, **options))
        if not batches:
            return pl.DataFrame()
        if len(batches) == 1:
            return batches[0]
        return pl.concat(batches)

    def _get_target_table(self, cursor: sqlite3.Cursor) -> str | None:
        """Extracts and validates the single table requirement."""
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")
        tables = cursor.fetchall()

        if len(tables) == 0:
            return None

        # Requirement: Multi-table -> error with clear message
        if len(tables) > 1:
            table_names = ", ".join(t[0] for t in tables)
            raise DatasetValidationException(
                f"Multiple tables found in SQLite database ({table_names}). "
                "Please provide a database with exactly one table."
            )

        return tables[0][0]

    def _process_rows(self, rows: list[tuple[Any, ...]]) -> list[list[Any]]:
        """Requirement: Handle BLOB -> string, NULL -> None, dates -> ISO string"""
        processed_rows = []
        for row in rows:
            new_row = []
            for val in row:
                if isinstance(val, bytes):
                    new_row.append(val.decode("utf-8", errors="replace"))
                elif hasattr(val, "isoformat"):
                    new_row.append(val.isoformat())
                else:
                    new_row.append(val)
            processed_rows.append(new_row)
        return processed_rows

    def read_batches(
        self,
        source: Source,
        *,
        batch_size: int | None = settings.STREAM_BATCH_SIZE,
        **options: Any,
    ) -> Iterator[pl.DataFrame]:
        temp_file_path = None
        try:
            # SQLite requires a physical file path to connect. If source is an IO stream,
            # we dump it to a temporary file first using a context manager.
            if hasattr(source, "read"):
                with tempfile.NamedTemporaryFile(delete=False, suffix=".sqlite") as temp_file:
                    temp_file_path = temp_file.name
                    shutil.copyfileobj(source, temp_file)
                db_path = temp_file_path
            else:
                db_path = str(source)

            with sqlite3.connect(db_path) as conn:
                cursor = conn.cursor()

                table_name = self._get_target_table(cursor)
                if not table_name:
                    yield pl.DataFrame()
                    return

                escaped_name = table_name.replace('"', '""')
                safe_table_name = f'"{escaped_name}"'

                cursor.execute(f"SELECT * FROM {safe_table_name}")
                col_names = [desc[0] for desc in cursor.description]

                while True:
                    rows = cursor.fetchmany(batch_size) if batch_size else cursor.fetchall()
                    if not rows:
                        break

                    processed_rows = self._process_rows(rows)

                    df = pl.DataFrame(processed_rows, schema=col_names, orient="row")
                    yield df

                    if not batch_size:
                        break
        finally:
            if temp_file_path:
                Path(temp_file_path).unlink(missing_ok=True)


@register_writer(Format.SQLITE)
class FormatWriterSqlite(FormatWriter):
    """
    NOTE: FormatWriterSqlite implements single-shot write() only.
    SQLite databases are random-access binary files. They cannot be incrementally
    appended to an open HTTP streaming response. Thus, write_batch() is not supported.
    """

    def write(self, df: pl.DataFrame, destination: Source, **options: Any) -> None:
        temp_file_path = None
        try:
            is_io = hasattr(destination, "write")
            if is_io:
                with tempfile.NamedTemporaryFile(delete=False, suffix=".sqlite") as temp_file:
                    temp_file_path = temp_file.name
                db_path = temp_file_path
            else:
                db_path = str(destination)

            with sqlite3.connect(db_path) as conn:
                cursor = conn.cursor()
                table_name = "dataset"

                # 1. Map Polars data types to SQLite data types
                columns = []
                for col_name, dtype in df.schema.items():
                    if dtype.is_numeric():
                        sql_type = "REAL" if dtype in (pl.Float32, pl.Float64) else "INTEGER"
                    else:
                        sql_type = "TEXT"

                    escaped_col = col_name.replace('"', '""')
                    safe_col_name = f'"{escaped_col}"'
                    columns.append(f"{safe_col_name} {sql_type}")

                # 2. CREATE TABLE
                create_stmt = f"CREATE TABLE {table_name} ({', '.join(columns)})"
                cursor.execute(f"DROP TABLE IF EXISTS {table_name}")
                cursor.execute(create_stmt)

                # 3. INSERT DATA
                if not df.is_empty():
                    placeholders = ", ".join(["?"] * len(df.columns))
                    insert_stmt = f"INSERT INTO {table_name} VALUES ({placeholders})"

                    # Polars iter_rows() handles conversion of rows to Python tuples
                    rows = df.iter_rows()
                    cursor.executemany(insert_stmt, rows)

                conn.commit()

            # If writing to an HTTP stream (IO), copy the completed temp file to the stream
            if is_io and temp_file_path:
                with open(temp_file_path, "rb") as f:
                    shutil.copyfileobj(f, destination)
        finally:
            if temp_file_path:
                Path(temp_file_path).unlink(missing_ok=True)
