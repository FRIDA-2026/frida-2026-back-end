from app.services.formats import csv  # noqa: F401 -- side effect: registers the CSV reader/writer
from app.services.formats import excel  # noqa: F401 -- side effect: registers the Excel reader/writer
from app.services.formats import (
    csv,  # noqa: F401 -- side effect: registers the CSV reader/writer
    parquet,  # noqa: F401 -- side effect: registers the Parquet reader
)
