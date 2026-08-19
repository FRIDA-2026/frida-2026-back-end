import sqlite3
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import polars as pl

from app.core.exceptions import DatasetValidationException, MalformedDatasetException
from app.services.formats.base import (
    Format,
    FormatReader,
    FormatWriter,
    Source,
    register_reader,
    register_writer,
)


class FormatReaderSqlite(FormatReader):
    """
    Reads datasets from SQLite databases.
    Requires a seekable source because SQLite is a binary database format.
    """

    requires_seekable_source = True

    def read(self, source: Source, **options: Any) -> pl.DataFrame:
        n_rows = options.get("n_rows")
        table_name = options.get("table_name")
        conn = self._get_connection(source)

        with conn:
            _table_name, col_names, rows, type_map = self._extract_table_data(
                conn, n_rows, target_table_name=table_name
            )

        df = pl.DataFrame(schema=col_names) if not rows else pl.DataFrame(rows, schema=col_names, orient="row")

        return self._restore_rich_types(df, col_names, type_map)

    def _get_connection(self, source: Source) -> sqlite3.Connection:
        if hasattr(source, "read"):
            content = source.read()
            if not content:
                raise MalformedDatasetException("Dataset file is empty (0 bytes).")
            try:
                conn = sqlite3.connect(":memory:")
                conn.deserialize(content)
                return conn
            except sqlite3.DatabaseError as e:
                raise MalformedDatasetException(f"Invalid or corrupted SQLite file: {e}") from e
        else:
            db_path = str(source)
            if Path(db_path).exists() and Path(db_path).stat().st_size == 0:
                raise MalformedDatasetException("Dataset file is empty (0 bytes).")
            try:
                return sqlite3.connect(db_path)
            except sqlite3.DatabaseError as e:
                raise MalformedDatasetException(f"Invalid or corrupted SQLite file: {e}") from e

    def _extract_table_data(
        self, conn: sqlite3.Connection, n_rows: int | None, target_table_name: str | None = None
    ) -> tuple[str, list[str], list[Any], dict[str, str]]:
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%';")
            tables = cursor.fetchall()
        except sqlite3.DatabaseError as e:
            raise MalformedDatasetException(f"Invalid or corrupted SQLite file: {e}") from e

        if not tables:
            raise MalformedDatasetException("No tables found in SQLite database.")

        table_names = [t[0] for t in tables]
        if target_table_name:
            if target_table_name not in table_names:
                raise DatasetValidationException(f"Table '{target_table_name}' not found in SQLite database.")
            table_name = target_table_name
        elif len(table_names) > 1:
            all_tables_str = ", ".join(table_names)
            raise DatasetValidationException(
                f"Multiple tables found in SQLite database ({all_tables_str}). "
                "Please provide a database with exactly one table."
            )
        else:
            table_name = table_names[0]
        escaped_name = table_name.replace('"', '""')
        safe_table_name = f'"{escaped_name}"'

        query = f"SELECT * FROM {safe_table_name}"
        if n_rows is not None:
            query += f" LIMIT {n_rows}"

        cursor.execute(query)
        rows = cursor.fetchall()
        col_names = [description[0] for description in cursor.description]

        cursor.execute(f"PRAGMA table_info({safe_table_name})")
        pragma_info = cursor.fetchall()
        type_map = {info[1]: info[2].upper() for info in pragma_info}

        return table_name, col_names, rows, type_map

    def _restore_rich_types(self, df: pl.DataFrame, col_names: list[str], type_map: dict[str, str]) -> pl.DataFrame:
        exprs = []
        for col in col_names:
            sql_type = type_map.get(col, "")

            if sql_type == "BOOLEAN":
                if df.schema[col] == pl.String:
                    exprs.append((pl.col(col).str.to_lowercase() == "true").alias(col))
                else:
                    exprs.append(pl.col(col).cast(pl.Boolean).alias(col))
            elif sql_type == "DATE":
                # Fix E501: Broken across multiple lines
                exprs.append(pl.col(col).cast(pl.String).str.strptime(pl.Date, "%Y-%m-%d", strict=False).alias(col))
            elif sql_type == "DATETIME":
                # Fix E501: Broken across multiple lines
                exprs.append(
                    pl.col(col).cast(pl.String).str.strptime(pl.Datetime, "%Y-%m-%d %H:%M:%S", strict=False).alias(col)
                )
            elif sql_type == "BLOB":
                exprs.append(pl.col(col).cast(pl.Binary).alias(col))

        if exprs:
            df = df.with_columns(exprs)
        return df

    def read_batches(
        self,
        source: Source,
        *,
        batch_size: int | None = 10000,
        **options: Any,
    ) -> Iterator[pl.DataFrame]:
        df = self.read(source, **options)
        if df.height == 0:
            yield df
            return

        chunk_size = batch_size if batch_size else df.height
        for i in range(0, df.height, chunk_size):
            yield df.slice(i, chunk_size)


@register_reader(Format.SQLITE)
class FormatReaderSqliteRegistered(FormatReaderSqlite):
    pass


@register_writer(Format.SQLITE)
class FormatWriterSqlite(FormatWriter):
    """
    Writes datasets to a SQLite database.
    """

    media_type = "application/x-sqlite3"

    def write(self, df: pl.DataFrame, destination: Source, **options: Any) -> None:
        self.write_batch(df, destination, is_first_batch=True, **options)

    def write_batch(self, df: pl.DataFrame, destination: Source, *, is_first_batch: bool, **options: Any) -> None:
        table_name = options.get("table_name", "dataset")
        safe_table_name = f'"{table_name.replace('"', '""')}"'

        is_io = hasattr(destination, "write")
        db_path = ":memory:" if is_io else str(destination)

        if is_first_batch and not is_io:
            Path(db_path).unlink(missing_ok=True)

        with sqlite3.connect(db_path) as conn:
            cursor = conn.cursor()

            if is_first_batch:
                col_defs = self._build_column_definitions(df)
                if not col_defs:
                    return
                create_stmt = f"CREATE TABLE {safe_table_name} ({', '.join(col_defs)});"
                cursor.execute(create_stmt)

            processed_df = self._prepare_dataframe_for_write(df)
            rows = processed_df.rows()

            if rows:
                placeholders = ", ".join(["?"] * len(df.columns))
                insert_stmt = f"INSERT INTO {safe_table_name} VALUES ({placeholders});"
                cursor.executemany(insert_stmt, rows)

            conn.commit()

            if is_io:
                destination.write(conn.serialize())

    def _build_column_definitions(self, df: pl.DataFrame) -> list[str]:
        col_defs = []
        for name, dtype in df.schema.items():
            if dtype == pl.Boolean:
                sqlite_type = "BOOLEAN"
            elif dtype == pl.Date:
                sqlite_type = "DATE"
            elif dtype in (pl.Datetime, pl.Time):
                sqlite_type = "DATETIME"
            elif dtype == pl.Binary:
                sqlite_type = "BLOB"
            elif dtype in (pl.Int8, pl.Int16, pl.Int32, pl.Int64, pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64):
                sqlite_type = "INTEGER"
            elif dtype in (pl.Float32, pl.Float64):
                sqlite_type = "REAL"
            else:
                sqlite_type = "TEXT"

            safe_col_name = f'"{name.replace('"', '""')}"'
            col_defs.append(f"{safe_col_name} {sqlite_type}")
        return col_defs

    def _prepare_dataframe_for_write(self, df: pl.DataFrame) -> pl.DataFrame:
        exprs = []
        for name, dtype in df.schema.items():
            if dtype == pl.Date:
                exprs.append(pl.col(name).cast(pl.String).alias(name))
            elif dtype in (pl.Datetime, pl.Time):
                exprs.append(pl.col(name).dt.strftime("%Y-%m-%d %H:%M:%S").alias(name))
            elif dtype == pl.Boolean:
                exprs.append(pl.col(name).cast(pl.Int8).alias(name))
            else:
                exprs.append(pl.col(name))
        return df.with_columns(exprs)
