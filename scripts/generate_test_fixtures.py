"""
Generates the deterministic dataset-format fixtures under tests/fixtures/.

The fixtures are committed to the repo, not built at test time, so every
test run reads the exact same bytes. Re-run this script only when a fixture
actually needs to change:

    uv run python scripts/generate_test_fixtures.py
"""

import json
import logging
import sqlite3
from pathlib import Path

import polars as pl
import xlsxwriter
import xlwt

logger = logging.getLogger(__name__)

FIXTURES_DIR = Path(__file__).resolve().parent.parent / "tests" / "fixtures"

# One small, deterministic schema reused across every format below, so tests
# reading different formats can share the same expectations.
SAMPLE_ROWS = [
    {"id": 1, "name": "Alice Silva", "email": "alice@example.com", "age": 30, "city": "Sao Paulo"},
    {"id": 2, "name": "Bob Santos", "email": "bob@example.com", "age": 25, "city": "Rio de Janeiro"},
    {"id": 3, "name": "Carol Lima", "email": "carol@example.com", "age": 40, "city": "Belo Horizonte"},
    {"id": 4, "name": "David Souza", "email": "david@example.com", "age": 35, "city": "Curitiba"},
    {"id": 5, "name": "Eve Costa", "email": "eve@example.com", "age": 28, "city": "Porto Alegre"},
]
COLUMNS = list(SAMPLE_ROWS[0].keys())


def _sample_df() -> pl.DataFrame:
    return pl.DataFrame(SAMPLE_ROWS)


def _empty_df() -> pl.DataFrame:
    schema = {"id": pl.Int64, "name": pl.Utf8, "email": pl.Utf8, "age": pl.Int64, "city": pl.Utf8}
    return pl.DataFrame(schema=schema)


def generate_sample_csv() -> None:
    _sample_df().write_csv(FIXTURES_DIR / "sample.csv")


def generate_sample_xlsx() -> None:
    """Two worksheets: the full sample, and a subset -- exercises multi-sheet handling."""
    workbook = xlsxwriter.Workbook(str(FIXTURES_DIR / "sample.xlsx"))
    _sample_df().write_excel(workbook=workbook, worksheet="dataset")
    _sample_df().head(2).write_excel(workbook=workbook, worksheet="subset")
    workbook.close()


def generate_sample_xls() -> None:
    """Legacy binary (BIFF/OLE2) format -- xlsxwriter/openpyxl can't write this, xlwt can."""
    path = FIXTURES_DIR / "sample.xls"
    workbook = xlwt.Workbook()
    sheet = workbook.add_sheet("dataset")
    for col_idx, col_name in enumerate(COLUMNS):
        sheet.write(0, col_idx, col_name)
    for row_idx, row in enumerate(SAMPLE_ROWS, start=1):
        for col_idx, col_name in enumerate(COLUMNS):
            sheet.write(row_idx, col_idx, row[col_name])
    workbook.save(str(path))


def generate_sample_json() -> None:
    (FIXTURES_DIR / "sample.json").write_text(json.dumps(SAMPLE_ROWS, indent=2) + "\n", encoding="utf-8")


def generate_sample_ndjson() -> None:
    lines = [json.dumps(row) for row in SAMPLE_ROWS]
    (FIXTURES_DIR / "sample.ndjson").write_text("\n".join(lines) + "\n", encoding="utf-8")


def generate_sample_parquet() -> None:
    _sample_df().write_parquet(FIXTURES_DIR / "sample.parquet")


def generate_sample_sqlite() -> None:
    path = FIXTURES_DIR / "sample.sqlite"
    path.unlink(missing_ok=True)  # idempotent regeneration
    conn = sqlite3.connect(path)
    try:
        conn.execute("CREATE TABLE dataset (id INTEGER PRIMARY KEY, name TEXT, email TEXT, age INTEGER, city TEXT)")
        conn.executemany(
            "INSERT INTO dataset (id, name, email, age, city) VALUES (?, ?, ?, ?, ?)",
            [(r["id"], r["name"], r["email"], r["age"], r["city"]) for r in SAMPLE_ROWS],
        )
        conn.commit()
    finally:
        conn.close()


def generate_malformed_csv() -> None:
    """A data row with more fields than the header. Polars rejects extra fields
    (though it tolerates missing ones), raising a ComputeError that
    FormatReaderCsv maps to MalformedDatasetException -- this fixture exists to
    exercise exactly that path."""
    lines = [",".join(COLUMNS)]
    for row in SAMPLE_ROWS[:2]:
        lines.append(",".join(str(row[c]) for c in COLUMNS))
    bad_row = [str(SAMPLE_ROWS[2][c]) for c in COLUMNS] + ["extra_field"]
    lines.append(",".join(bad_row))
    (FIXTURES_DIR / "malformed.csv").write_text("\n".join(lines) + "\n", encoding="utf-8")


def generate_empty_csv() -> None:
    (FIXTURES_DIR / "empty.csv").write_text(",".join(COLUMNS) + "\n", encoding="utf-8")


def generate_empty_xlsx() -> None:
    _empty_df().write_excel(FIXTURES_DIR / "empty.xlsx", worksheet="dataset")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    FIXTURES_DIR.mkdir(parents=True, exist_ok=True)

    generators = (
        generate_sample_csv,
        generate_sample_xlsx,
        generate_sample_xls,
        generate_sample_json,
        generate_sample_ndjson,
        generate_sample_parquet,
        generate_sample_sqlite,
        generate_malformed_csv,
        generate_empty_csv,
        generate_empty_xlsx,
    )
    for generate in generators:
        generate()
        logger.info("generated %s", generate.__name__.removeprefix("generate_"))


if __name__ == "__main__":
    main()
