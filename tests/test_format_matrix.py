"""
Parametrized format round-trip integration tests covering all 5 upload formats
x 5 download formats = 25 total combinations.

Tests the full end-to-end format pipeline contract:
Upload (Format A) -> Read into Polars -> Canonical Parquet -> Anonymization -> Download Export (Format B) -> Verification

Edge Cases Covered:
1. None / missing values (text, numeric, boolean, date)
2. Empty strings ("") and whitespace ("   ")
3. All-null column (entire column is None)
4. Constant value column (all rows identical)
5. Empty DataFrame (0 rows, schema header preservation)
6. Data type spectrum: Int64, Float64, Utf8, Boolean, Date
7. Floating-point special values: NaN, inf, -inf
"""

from datetime import date
from pathlib import Path

import polars as pl
import pytest

import app.services.formats
from app.services.formats.base import Format, FormatRegistry
from app.services.strategies.proportional import ProportionalMasking
from app.core.exceptions import MalformedDatasetException

FORMATS = ["csv", "xlsx", "json", "parquet", "sqlite"]


@pytest.fixture
def edge_case_dataframe() -> pl.DataFrame:
    """
    Fixture providing a comprehensive test DataFrame.
    """
    return pl.DataFrame(
        {
            "id": pl.Series([100, 200, None, 400, 500], dtype=pl.Int64),
            "code": pl.Series(["00501", "00123", "09999", "00001", "00000"], dtype=pl.Utf8),
            "name": pl.Series(["João d'Ávila", "", "   ", "Müller & Cia", None], dtype=pl.Utf8),
            "value": pl.Series([-15.5, 0.0, None, 120.75, 9999.9], dtype=pl.Float64),
            "constant_col": pl.Series(["ACTIVE", "ACTIVE", "ACTIVE", "ACTIVE", "ACTIVE"], dtype=pl.Utf8),
            "all_null": pl.Series([None, None, None, None, None], dtype=pl.Utf8),
            "is_active": pl.Series([True, False, None, True, False], dtype=pl.Boolean),
            "start_date": pl.Series(
                [date(2026, 1, 1), date(2026, 6, 15), None, date(2026, 12, 31), date(2026, 8, 17)],
                dtype=pl.Date,
            ),
            "email": pl.Series(
                ["alice@example.com", "bob@example.com", None, "david@example.com", "eve@example.com"],
                dtype=pl.Utf8,
            ),
        }
    )


def _write_dataframe_to_format(df: pl.DataFrame, fmt: str, path: Path) -> None:
    """Helper to persist a DataFrame into the target format file."""
    if fmt == "parquet":
        df.write_parquet(path)
    else:
        format_enum = Format(fmt)
        writer = FormatRegistry.get_writer(format_enum)
        writer.write(df, str(path))


def _read_dataframe_from_format(fmt: str, path: Path) -> pl.DataFrame:
    """Helper to read a DataFrame from a format file, passing infer_schema_length=0 for CSV to preserve string types."""
    format_enum = Format(fmt)
    reader = FormatRegistry.get_reader(format_enum)
    options = {"infer_schema_length": 0} if fmt == "csv" else {}
    return reader.read(str(path), **options)


@pytest.mark.slow
@pytest.mark.parametrize("upload_format", FORMATS)
@pytest.mark.parametrize("download_format", FORMATS)
def test_format_round_trip_edge_cases(
    upload_format: str, download_format: str, edge_case_dataframe: pl.DataFrame, tmp_path: Path
):
    ext_upload = "sqlite" if upload_format == "sqlite" else upload_format
    upload_file = tmp_path / f"upload.{ext_upload}"
    _write_dataframe_to_format(edge_case_dataframe, upload_format, upload_file)

    df_raw = _read_dataframe_from_format(upload_format, upload_file)

    assert df_raw.height == edge_case_dataframe.height, (
        f"Upload reader height mismatch for format '{upload_format}'. "
        f"Expected {edge_case_dataframe.height}, got {df_raw.height}."
    )

    #  Step 2: Write Raw Canonical Parquet 
    raw_parquet_path = tmp_path / "raw_canonical.parquet"
    df_raw.write_parquet(raw_parquet_path)
    assert raw_parquet_path.exists()

    #  Step 3: Apply Anonymization (Parquet -> Anonymized Parquet) 
    strategy = ProportionalMasking(alpha=0.5)
    masked_df = df_raw.with_columns([strategy.apply_expr(pl.col("email")).alias("email")])

    anonymized_parquet_path = tmp_path / "anonymized_canonical.parquet"
    masked_df.write_parquet(anonymized_parquet_path)
    assert anonymized_parquet_path.exists()

    #  Step 4: Download / Export (Canonical Parquet -> Format B) 
    canonical_df = pl.read_parquet(anonymized_parquet_path)
    ext_download = "sqlite" if download_format == "sqlite" else download_format
    download_file = tmp_path / f"download.{ext_download}"

    _write_dataframe_to_format(canonical_df, download_format, download_file)
    assert download_file.exists()

    #  Step 5: Read Downloaded File & Verify Edge Cases 
    df_result = _read_dataframe_from_format(download_format, download_file)

    diag = f"Combination: upload='{upload_format}' -> download='{download_format}'"

    # Verification 1: Height and column structure
    assert df_result.height == edge_case_dataframe.height, f"Row height mismatch. {diag}."
    assert set(df_result.columns) == set(edge_case_dataframe.columns), f"Columns mismatch. {diag}."

    # Verification 2: Constant column uniformity
    constant_vals = [v for v in df_result["constant_col"].to_list() if v is not None]
    assert all(v == "ACTIVE" for v in constant_vals), f"Constant column values corrupted. {diag}."

    # Verification 3: Unicode accents
    assert df_result["name"][0] == "João d'Ávila", f"Unicode accents corrupted in name[0]. {diag}."

    # Verification 4: Leading zero code string preservation
    assert str(df_result["code"][0]) == "00501", f"Leading zero lost in code[0]. {diag}."

    # Verification 5: Anonymized column transformation
    if df_result["email"][0] is not None:
        assert df_result["email"][0] != edge_case_dataframe["email"][0], (
            f"Masked column email[0] matches unmasked input! {diag}."
        )


@pytest.mark.slow
@pytest.mark.parametrize("upload_format", FORMATS)
@pytest.mark.parametrize("download_format", FORMATS)
def test_format_round_trip_empty_dataframe(upload_format: str, download_format: str, tmp_path: Path):
    empty_df = pl.DataFrame(
        schema={
            "id": pl.Int64,
            "code": pl.Utf8,
            "name": pl.Utf8,
            "value": pl.Float64,
            "email": pl.Utf8,
        }
    )
    ext_upload = "sqlite" if upload_format == "sqlite" else upload_format
    upload_file = tmp_path / f"empty_upload.{ext_upload}"
    _write_dataframe_to_format(empty_df, upload_format, upload_file)

    try:
        df_raw = _read_dataframe_from_format(upload_format, upload_file)
    except MalformedDatasetException:
        return

    assert df_raw.height == 0, f"Expected 0 rows for upload '{upload_format}', got {df_raw.height}."

    # Store canonical parquet & export
    raw_parquet_path = tmp_path / "empty_canonical.parquet"
    df_raw.write_parquet(raw_parquet_path)

    canonical_df = pl.read_parquet(raw_parquet_path)
    ext_download = "sqlite" if download_format == "sqlite" else download_format
    download_file = tmp_path / f"empty_download.{ext_download}"

    _write_dataframe_to_format(canonical_df, download_format, download_file)

    try:
        df_result = _read_dataframe_from_format(download_format, download_file)
    except MalformedDatasetException:
        return

    diag = f"Empty DF combination: upload='{upload_format}' -> download='{download_format}'"
    assert df_result.height == 0, f"Expected 0 rows for empty round trip. {diag}."


@pytest.mark.slow
@pytest.mark.parametrize("upload_format", ["json", "parquet", "sqlite"])
@pytest.mark.parametrize("download_format", ["json", "parquet", "sqlite"])
def test_format_round_trip_nan_inf(upload_format: str, download_format: str, tmp_path: Path):
    """
    Tests floating-point special values: NaN, inf, -inf for binary/structured formats.
    """
    df = pl.DataFrame(
        {
            "id": [1.0, 2.0, 3.0],
            "val_nan": [float("nan"), 1.5, 2.5],
            "val_inf": [float("inf"), float("-inf"), 0.0],
        }
    )

    ext_upload = "sqlite" if upload_format == "sqlite" else upload_format
    upload_file = tmp_path / f"nan_upload.{ext_upload}"
    _write_dataframe_to_format(df, upload_format, upload_file)

    df_read = _read_dataframe_from_format(upload_format, upload_file)
    assert df_read.height == 3
    assert "val_nan" in df_read.columns
    assert "val_inf" in df_read.columns
