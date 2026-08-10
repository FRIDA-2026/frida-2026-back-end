"""
Unit tests for the format detection/reader/writer interfaces in
app.services.formats. Covers detect() priority order and its edge cases,
plus the CSV and Parquet adapters that prove the interface out end to end.
"""

import io
import sqlite3
from pathlib import Path

import polars as pl
import pytest
from polars.testing import assert_frame_equal

from app.core.exceptions import DatasetFileTypeException, DatasetValidationException, MalformedDatasetException
from app.services.formats.base import Format, FormatReader, FormatRegistry, FormatWriter
from app.services.formats.csv import FormatReaderCsv, FormatWriterCsv
from app.services.formats.parquet import FormatReaderParquet
from app.services.formats.sqlite import FormatReaderSqlite, FormatWriterSqlite

# ── detect(): override ──────────────────────────────────────────────


def test_detect_override_wins_over_everything():
    """An override beats both the (wrong) extension and the (JSON-like) content."""
    assert FormatReader.detect("data.csv", override=Format.JSON) is Format.JSON


def test_detect_override_accepts_plain_string():
    assert FormatReader.detect("data.bin", override="parquet") is Format.PARQUET


def test_detect_override_with_unknown_value_raises_domain_exception():
    """An invalid override must not leak a raw ValueError past the module's error handling."""
    with pytest.raises(DatasetFileTypeException):
        FormatReader.detect("data.bin", override="xml")


# ── detect(): extension ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("filename", "expected"),
    [
        ("dataset.csv", Format.CSV),
        ("dataset.CSV", Format.CSV),
        ("dataset.xlsx", Format.XLSX),
        ("dataset.xls", Format.XLS),
        ("dataset.json", Format.JSON),
        ("dataset.parquet", Format.PARQUET),
        ("dataset.sqlite", Format.SQLITE),
        ("dataset.db", Format.SQLITE),
    ],
)
def test_detect_by_extension(filename, expected):
    assert FormatReader.detect(filename) is expected


def test_detect_by_extension_accepts_path_object():
    """`Path` sources take a different `_source_name` branch than plain strings."""
    assert FormatReader.detect(Path("dataset.csv")) is Format.CSV


def test_detect_extension_wins_over_content():
    """
    A .csv-named file containing JSON bytes is still detected as CSV: the
    extension is trusted over the real content. It fails later, at parse
    time, with a clear error -- not silently as the wrong format.
    """
    stream = io.BytesIO(b'{"a": 1}')
    stream.name = "dataset.csv"
    assert FormatReader.detect(stream) is Format.CSV


def test_detect_uses_upload_file_style_filename_attribute():
    """FastAPI's UploadFile exposes `.filename`, not `.name`."""

    class FakeUploadFile:
        filename = "dataset.parquet"

        def read(self, *_args, **_kwargs):
            raise AssertionError(
                "should not need to read content when filename is present"
            )

    assert FormatReader.detect(FakeUploadFile()) is Format.PARQUET


# ── detect(): content sniffing fallback ─────────────────────────────


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        (b"a,b,c\n1,2,3\n", Format.CSV),
        (b'{"a": 1}', Format.JSON),
        (b"  [1, 2, 3]", Format.JSON),
        (b"PAR1" + b"\x00" * 20, Format.PARQUET),
        (b"SQLite format 3\x00" + b"\x00" * 20, Format.SQLITE),
        (b"PK\x03\x04" + b"\x00" * 20, Format.XLSX),
        (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 20, Format.XLS),
    ],
)
def test_detect_sniffs_content_when_no_name(content, expected):
    assert FormatReader.detect(io.BytesIO(content)) is expected


def test_detect_sniffs_json_past_leading_whitespace_beyond_old_16_byte_buffer():
    """Regression test: the sniff buffer must be large enough that >16 bytes of
    leading whitespace before JSON's first token doesn't misdetect as CSV."""
    content = (b" " * 40) + b'{"a": 1}'
    assert FormatReader.detect(io.BytesIO(content)) is Format.JSON


def test_detect_sniffs_file_without_extension(tmp_path):
    path = tmp_path / "no_extension_dataset"
    path.write_bytes(b"a,b\n1,2\n")
    assert FormatReader.detect(str(path)) is Format.CSV


def test_detect_sniffs_text_mode_stream():
    """A text-mode stream's `.read()` returns `str`, not `bytes` -- `_peek` must encode it."""
    stream = io.StringIO("a,b,c\n1,2,3\n")
    assert FormatReader.detect(stream) is Format.CSV


def test_detect_non_seekable_stream_without_name_or_override_raises():
    class NonSeekableStream:
        def seekable(self):
            return False

    with pytest.raises(DatasetFileTypeException):
        FormatReader.detect(NonSeekableStream())


def test_detect_leaves_stream_position_unchanged():
    stream = io.BytesIO(b"a,b,c\n1,2,3\n")
    FormatReader.detect(stream)
    assert stream.tell() == 0
    assert stream.read() == b"a,b,c\n1,2,3\n"


# ── FormatRegistry ───────────────────────────────────────────────────


def test_registry_returns_csv_reader_and_writer():
    assert isinstance(FormatRegistry.get_reader(Format.CSV), FormatReaderCsv)
    assert isinstance(FormatRegistry.get_writer(Format.CSV), FormatWriterCsv)


def test_registry_raises_for_unregistered_format():
    with pytest.raises(DatasetFileTypeException):
        FormatRegistry.get_reader(Format.JSON)


# ── FormatReaderCsv / FormatWriterCsv ────────────────────────────────


def test_format_reader_csv_reads_existing_csv_file(tmp_path):
    path = tmp_path / "dataset.csv"
    path.write_text("name,age\nAlice,30\nBob,40\n")

    df = FormatReaderCsv().read(str(path))

    assert df.columns == ["name", "age"]
    assert df.to_dicts() == [{"name": "Alice", "age": 30}, {"name": "Bob", "age": 40}]


def test_format_reader_csv_read_batches_streams_all_rows(tmp_path):
    path = tmp_path / "dataset.csv"
    rows = "\n".join(f"row{i},{i}" for i in range(10))
    path.write_text(f"name,n\n{rows}\n")

    batches = list(FormatReaderCsv().read_batches(str(path), batch_size=3))

    assert len(batches) > 1
    total = pl.concat(batches)
    assert total.height == 10
    assert total["n"].to_list() == list(range(10))


def test_format_reader_csv_raises_malformed_dataset_exception_on_ragged_rows():
    bad_csv = io.BytesIO(b"a,b,c\n1,2,3\n4,5,6,7\n")
    with pytest.raises(MalformedDatasetException):
        FormatReaderCsv().read(bad_csv)


def test_format_reader_csv_read_batches_raises_malformed_dataset_exception_on_ragged_rows():
    bad_csv = io.BytesIO(b"a,b,c\n1,2,3\n4,5,6,7\n")
    with pytest.raises(MalformedDatasetException):
        list(FormatReaderCsv().read_batches(bad_csv, batch_size=10))


def test_format_reader_csv_raises_malformed_dataset_exception_on_empty_file():
    """Regression test: an empty file raises pl.exceptions.NoDataError, a
    PolarsError but not a ComputeError -- must still map to our domain exception."""
    with pytest.raises(MalformedDatasetException):
        FormatReaderCsv().read(io.BytesIO(b""))


def test_format_reader_csv_read_batches_raises_malformed_dataset_exception_on_empty_file():
    with pytest.raises(MalformedDatasetException):
        list(FormatReaderCsv().read_batches(io.BytesIO(b""), batch_size=10))


def test_format_writer_csv_round_trips_through_format_reader_csv(tmp_path):
    df = pl.DataFrame({"name": ["Alice", "Bob"], "age": [30, 40]})
    path = tmp_path / "out.csv"

    FormatWriterCsv().write(df, str(path))
    result = FormatReaderCsv().read(str(path))

    assert result.to_dicts() == df.to_dicts()


def test_format_writer_csv_write_batch_suppresses_header_after_first_batch():
    batch1 = pl.DataFrame({"a": [1, 2]})
    batch2 = pl.DataFrame({"a": [3, 4]})
    writer = FormatWriterCsv()

    buf1 = io.BytesIO()
    writer.write_batch(batch1, buf1, is_first_batch=True)
    buf2 = io.BytesIO()
    writer.write_batch(batch2, buf2, is_first_batch=False)

    assert buf1.getvalue() == b"a\n1\n2\n"
    assert buf2.getvalue() == b"3\n4\n"


def test_format_writer_write_batch_default_raises_not_implemented():
    """A writer that doesn't override write_batch() must fail with a clear,
    deliberate error -- not a confusing TypeError from mismatched kwargs
    forwarded into a format-specific write() it was never designed for."""

    class _BareWriter(FormatWriter):
        media_type = "application/octet-stream"

        def write(self, df, destination, **options):
            pass

    with pytest.raises(NotImplementedError, match="does not support incremental"):
        _BareWriter().write_batch(
            pl.DataFrame({"a": [1]}), io.BytesIO(), is_first_batch=True
        )


# ── FormatReaderParquet ───────────────────────────────────────────────


def test_registry_returns_parquet_reader():
    assert isinstance(FormatRegistry.get_reader(Format.PARQUET), FormatReaderParquet)


def test_format_reader_parquet_reads_existing_parquet_file(tmp_path):
    df = pl.DataFrame({"name": ["Alice", "Bob"], "age": [30, 40]})
    path = tmp_path / "dataset.parquet"
    df.write_parquet(path)

    result = FormatReaderParquet().read(str(path))

    assert result.to_dicts() == df.to_dicts()


def test_format_reader_parquet_read_batches_streams_all_rows_in_bounded_chunks(
    tmp_path,
):
    df = pl.DataFrame({"n": list(range(10))})
    path = tmp_path / "dataset.parquet"
    df.write_parquet(path)

    batches = list(FormatReaderParquet().read_batches(str(path), batch_size=3))

    assert len(batches) > 1
    assert all(b.height <= 3 for b in batches)
    total = pl.concat(batches)
    assert total["n"].to_list() == list(range(10))


def test_format_reader_parquet_read_batches_on_empty_file_still_yields_schema(tmp_path):
    """Regression test for a real gap found during implementation: Polars'
    collect_batches() yields zero batches for a 0-row file, which would
    silently drop the header when streaming an empty dataset to CSV. The
    reader must still yield one empty-but-schema-carrying frame."""
    df = pl.DataFrame({"a": [], "b": []}, schema={"a": pl.Int64, "b": pl.Utf8})
    path = tmp_path / "empty.parquet"
    df.write_parquet(path)

    batches = list(FormatReaderParquet().read_batches(str(path)))

    assert len(batches) == 1
    assert batches[0].height == 0
    assert batches[0].columns == ["a", "b"]


# ── FormatReaderSqlite / FormatWriterSqlite ────────────────────────────


def test_format_reader_sqlite_rejects_postgres_sql(tmp_path: Path):
    """EDGE CASE: .sql files (PostgreSQL dumps) should be rejected early."""
    file_path = tmp_path / "dump.sql"
    file_path.write_text("CREATE TABLE test (id INT);")

    with pytest.raises(
        DatasetValidationException,
        match=r"PostgreSQL dumps \(.sql\) are not yet supported",
    ):
        FormatReader.detect(str(file_path))


def test_format_reader_sqlite_rejects_multi_table(tmp_path: Path):
    """EDGE CASE: SQLite DBs with > 1 table are blocked with an actionable message."""
    file_path = tmp_path / "multi.sqlite"


    with sqlite3.connect(file_path) as conn:
        conn.execute("CREATE TABLE users (id INT)")
        conn.execute("CREATE TABLE posts (id INT)")

    reader = FormatReaderSqlite()
    with pytest.raises(
        DatasetValidationException, match="Multiple tables found in SQLite database"
    ):
        reader.read(str(file_path))


def test_format_reader_sqlite_handles_types(tmp_path: Path):
    """Validates business rules: BLOB -> string, NULL -> None."""
    file_path = tmp_path / "types.sqlite"

    with sqlite3.connect(file_path) as conn:
        conn.execute(
            "CREATE TABLE data (blob_col BLOB, null_col INTEGER, text_col TEXT)"
        )

        conn.execute(
            "INSERT INTO data VALUES (?, ?, ?)",
            (b"hello raw bytes", None, "normal text"),
        )

    reader = FormatReaderSqlite()
    df = reader.read(str(file_path))


    assert df["blob_col"][0] == "hello raw bytes"  # BLOB to string
    assert df["null_col"][0] is None  # NULL to None
    assert df["text_col"][0] == "normal text"


def test_format_writer_sqlite_round_trips(tmp_path: Path):
    """ACCEPTANCE CRITERION: Upload -> Parquet -> Download round-trips correctly."""
    file_path = tmp_path / "roundtrip.sqlite"

    original_df = pl.DataFrame(
        {
            "id": pl.Series([1, 2], dtype=pl.Int64),
            "name": pl.Series(["Alice", "Bob"], dtype=pl.Utf8),
            "score": pl.Series([10.5, 20.2], dtype=pl.Float64),
        }
    )

    writer = FormatWriterSqlite()
    writer.write(original_df, str(file_path))


    assert file_path.exists()

    reader = FormatReaderSqlite()
    roundtrip_df = reader.read(str(file_path))

    assert_frame_equal(original_df, roundtrip_df)
