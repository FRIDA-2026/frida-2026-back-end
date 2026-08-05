from app.services.formats import (
    csv,  # noqa: F401 -- side effect: registers the CSV reader/writer
    excel,  # noqa: F401 -- side effect: registers the Excel reader/writer
    parquet,  # noqa: F401 -- side effect: registers the Parquet reader
)
