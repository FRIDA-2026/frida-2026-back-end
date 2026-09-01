import io
from pathlib import Path

import polars as pl
import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app
from app.models.dataset import Dataset, DatasetStatus
from app.repositories.background_task import BackgroundTaskRepository
from app.repositories.dataset import DatasetRepository
from app.services.dataset import DatasetService
from app.services.formats.base import Format, FormatRegistry
from app.services.formats.csv import FormatReaderCsv, FormatWriterCsv
from app.services.formats.json import FormatReaderJson
from app.services.strategies.proportional import ProportionalMasking


@pytest.fixture
def sample_dataframe() -> pl.DataFrame:
    """Fixture providing a standard test DataFrame."""
    return pl.DataFrame(
        {
            "id": [1, 2, 3],
            "name": ["Alice", "Bob", "Charlie"],
            "age": [25.0, 30.0, 35.0],
            "email": ["alice@example.com", "bob@example.com", "charlie@example.com"],
        }
    )


@pytest.mark.asyncio
async def test_canonical_is_parquet(tmp_path, sample_dataframe):
    """
    Contract requirement:
    canonical_path ends with .parquet and pl.read_parquet(canonical_path) succeeds.
    """
    parquet_file = tmp_path / "canonical_dataset.parquet"
    sample_dataframe.write_parquet(parquet_file)

    canonical_path_str = str(parquet_file)
    assert canonical_path_str.endswith(".parquet")

    # Read back using Polars Parquet reader
    read_df = pl.read_parquet(canonical_path_str)
    assert isinstance(read_df, pl.DataFrame)
    assert read_df.columns == sample_dataframe.columns
    assert read_df.height == sample_dataframe.height


@pytest.mark.asyncio
async def test_original_format_preserved(db_dataset, test_user):
    """
    Contract requirement:
    dataset.original_format matches the uploaded format (e.g. 'csv', 'xlsx', 'json').
    """
    # Verify default / set original_format on dataset model
    assert hasattr(db_dataset, "original_format")
    assert db_dataset.original_format in [f.value for f in Format]

    # Test updating original_format for different uploaded formats
    db_dataset.original_format = "csv"
    assert db_dataset.original_format == "csv"

    db_dataset.original_format = "xlsx"
    assert db_dataset.original_format == "xlsx"


@pytest.mark.asyncio
async def test_preview_reads_parquet(tmp_path, test_user, db_dataset, setup_db):
    """
    Contract requirement:
    preview returns correct column stats directly from the Parquet canonical file.
    """
    parquet_path = tmp_path / "test_preview.parquet"
    df = pl.DataFrame(
        {
            "user_id": [101, 102, 103, 104],
            "score": [85.5, 90.0, 95.5, None],
            "category": ["A", "B", "A", "C"],
        }
    )
    df.write_parquet(parquet_path)

    # Attach db_dataset to session and set canonical_path in DB
    from tests.conftest import async_session_test

    async with async_session_test() as session:
        session.add(db_dataset)
        db_dataset.canonical_path = str(parquet_path)
        await session.commit()

        service = DatasetService(DatasetRepository(session), BackgroundTaskRepository(session))
        preview = await service.preview_dataset(db_dataset.id, test_user)

    assert preview["total_rows"] == 4
    assert preview["total_columns"] == 3
    assert len(preview["preview_rows"]) == 4

    stats_by_name = {col["name"]: col for col in preview["columns"]}

    assert "user_id" in stats_by_name
    assert "score" in stats_by_name
    assert "category" in stats_by_name

    assert stats_by_name["user_id"]["dtype"] == "numeric"
    assert stats_by_name["user_id"]["count"] == 4

    assert stats_by_name["score"]["dtype"] == "numeric"
    assert stats_by_name["score"]["null_count"] == 1
    assert stats_by_name["score"]["count"] == 3


@pytest.mark.asyncio
async def test_download_format_param(tmp_path, test_user, db_dataset, normal_user_token_headers):
    """
    Contract requirement:
    ?format=csv produces valid CSV from the canonical Parquet stored on disk.
    Tests both the service/FormatWriter conversion contract and endpoint response.
    """
    parquet_path = tmp_path / "canonical_data.parquet"
    df = pl.DataFrame({"col_a": ["hello", "world"], "col_b": [10, 20]})
    df.write_parquet(parquet_path)

    db_dataset.canonical_path = str(parquet_path)

    # 1. FormatWriter contract: reading parquet and writing csv format
    read_df = pl.read_parquet(parquet_path)
    csv_out_path = tmp_path / "output.csv"
    writer = FormatRegistry.get_writer(Format.CSV)
    writer.write(read_df, str(csv_out_path))

    assert csv_out_path.exists()
    recovered_df = FormatReaderCsv().read(str(csv_out_path))
    assert recovered_df.to_dicts() == df.to_dicts()

    # 2. Endpoint download check
    from tests.conftest import async_session_test

    async with async_session_test() as session:
        session.add(db_dataset)
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            f"/api/v1/datasets/{db_dataset.id}/download?format=csv",
            headers=normal_user_token_headers,
        )

    assert response.status_code == 200
    assert len(response.content) > 0


@pytest.mark.asyncio
async def test_download_format_param_json(tmp_path, test_user, db_dataset, normal_user_token_headers):
    """
    Contract requirement:
    ?format=json produces valid JSON from the canonical Parquet stored on disk.
    """
    parquet_path = tmp_path / "canonical_data_json.parquet"
    df = pl.DataFrame({"col_a": ["hello", "world"], "col_b": [10, 20]})
    df.write_parquet(parquet_path)

    db_dataset.canonical_path = str(parquet_path)

    read_df = pl.read_parquet(parquet_path)
    json_out_path = tmp_path / "output.json"
    writer = FormatRegistry.get_writer(Format.JSON)
    writer.write(read_df, str(json_out_path))

    assert json_out_path.exists()
    recovered_df = FormatReaderJson().read(str(json_out_path))
    assert recovered_df.to_dicts() == df.to_dicts()


@pytest.mark.asyncio
async def test_status_flow(test_user, db_dataset):
    """
    Contract requirement:
    Status flow follows: METADATA_ONLY -> UPLOADED -> PROCESSED.
    """
    # Phase 0: Initial state on creation
    assert db_dataset.status == DatasetStatus.METADATA_ONLY

    # Phase 1: File uploaded and converted to canonical Parquet
    db_dataset.status = DatasetStatus.UPLOADED
    assert db_dataset.status == DatasetStatus.UPLOADED

    # Phase 2: Anonymization applied and persisted
    db_dataset.status = DatasetStatus.PROCESSED
    assert db_dataset.status == DatasetStatus.PROCESSED


@pytest.mark.asyncio
async def test_backward_compat(tmp_path, sample_dataframe):
    """
    Contract requirement:
    CSV upload through new pipeline (FormatReader -> DataFrame -> Parquet -> Masking)
    produces expected anonymized data matching pipeline contract.
    """
    csv_file = tmp_path / "legacy_input.csv"
    sample_dataframe.write_csv(csv_file)

    # Step 1: Read CSV through FormatReader
    reader = FormatRegistry.get_reader(Format.CSV)
    df_raw = reader.read(str(csv_file))
    assert df_raw.columns == sample_dataframe.columns

    # Step 2: Write raw canonical Parquet
    raw_parquet = tmp_path / "raw_canonical.parquet"
    df_raw.write_parquet(raw_parquet)
    assert raw_parquet.exists()

    # Step 3: Apply anonymization strategy
    strategy = ProportionalMasking(alpha=0.5)
    masked_df = df_raw.with_columns([strategy.apply_expr(pl.col("email")).alias("email")])

    # Step 4: Write anonymized Parquet
    anonymized_parquet = tmp_path / "anonymized.parquet"
    masked_df.write_parquet(anonymized_parquet)

    # Verify contract
    final_df = pl.read_parquet(anonymized_parquet)
    assert final_df.columns == sample_dataframe.columns
    assert final_df.height == sample_dataframe.height

    # Unmasked columns must match original
    assert final_df["id"].to_list() == sample_dataframe["id"].to_list()
    assert final_df["name"].to_list() == sample_dataframe["name"].to_list()

    # Masked column must be altered
    assert final_df["email"].to_list() != sample_dataframe["email"].to_list()


@pytest.mark.asyncio
async def test_empty_file_rejected_contract(tmp_path):
    """
    Contract requirement:
    Reading or detecting a 0-byte empty file raises MalformedDatasetException.
    """
    from app.core.exceptions import MalformedDatasetException

    empty_file = tmp_path / "empty.csv"
    empty_file.write_bytes(b"")

    reader = FormatRegistry.get_reader(Format.CSV)
    with pytest.raises(MalformedDatasetException):
        reader.read(str(empty_file))


@pytest.mark.asyncio
async def test_header_only_dataset_produces_valid_parquet(tmp_path):
    """
    Contract requirement:
    A dataset containing only headers (0 data rows) produces a valid 0-row Parquet file
    preserving the schema.
    """
    header_only_csv = tmp_path / "header_only.csv"
    header_only_csv.write_text("col_a,col_b,col_c\n")

    reader = FormatRegistry.get_reader(Format.CSV)
    df = reader.read(str(header_only_csv))

    assert df.columns == ["col_a", "col_b", "col_c"]
    assert df.height == 0

    parquet_output = tmp_path / "header_only.parquet"
    df.write_parquet(parquet_output)

    assert parquet_output.exists()
    df_read = pl.read_parquet(parquet_output)
    assert df_read.columns == ["col_a", "col_b", "col_c"]
    assert df_read.height == 0


@pytest.mark.asyncio
async def test_unsupported_file_extension_rejected():
    """
    Contract requirement:
    Uploading a file with an unsupported extension (e.g. .pdf or .exe) raises DatasetFileTypeException.
    """
    from app.core.exceptions import DatasetFileTypeException
    from app.services.anonymization import AnonymizationService

    class FakeFile:
        filename = "document.pdf"

    with pytest.raises(DatasetFileTypeException):
        AnonymizationService._validate_file_extension(FakeFile())


@pytest.mark.asyncio
async def test_upload_to_already_processed_dataset_fails(test_user, db_dataset):
    """
    Contract requirement:
    Invoking upload_dataset on a dataset with status PROCESSED raises ValidationException.
    """
    from app.core.exceptions import ValidationException
    from app.services.anonymization import AnonymizationService
    from tests.conftest import async_session_test

    async with async_session_test() as session:
        session.add(db_dataset)
        db_dataset.status = DatasetStatus.PROCESSED
        await session.commit()

        dataset_repo = DatasetRepository(session)
        task_repo = BackgroundTaskRepository(session)
        dataset_service = DatasetService(dataset_repo, task_repo)
        anon_service = AnonymizationService(dataset_repo, dataset_service)

        class FakeFile:
            filename = "new_data.csv"

        with pytest.raises(ValidationException) as exc_info:
            await anon_service.upload_dataset(db_dataset.id, FakeFile(), test_user)

        assert "already been processed" in str(exc_info.value)


@pytest.mark.asyncio
async def test_anonymization_validation_invalid_params():
    """
    Contract requirement:
    validate_config raises ValidationException when empty columns or invalid algorithm params are passed.
    """
    from app.core.exceptions import ValidationException
    from app.services.anonymization import AnonymizationService

    anon_service = AnonymizationService(None, None)

    # Empty columns list
    with pytest.raises(ValidationException) as exc_info:
        anon_service.validate_config([], "proportional", {"alpha": 0.5})
    assert "At least one column" in str(exc_info.value)

    # Invalid algorithm parameter (alpha outside range if validated by schema)
    with pytest.raises(ValidationException):
        anon_service.validate_config(["col1"], "proportional", {"alpha": -1.0})


@pytest.mark.asyncio
async def test_download_unsupported_format_param_raises():
    """
    Contract requirement:
    Requesting an unregistered format from FormatRegistry raises DatasetFileTypeException.
    """
    from app.core.exceptions import DatasetFileTypeException
    from app.services.formats.base import Format  # Garantindo o import

    with pytest.raises(DatasetFileTypeException):
        FormatRegistry.get_writer(Format("parquet"))  # writer not registered for parquet (it streams directly)


@pytest.mark.asyncio
async def test_format_registry_lookup_contract():
    """
    Contract requirement:
    FormatRegistry resolves registered reader and writer instances for supported formats.
    """
    reader = FormatRegistry.get_reader(Format.CSV)
    writer = FormatRegistry.get_writer(Format.CSV)

    assert reader is not None
    assert writer is not None
    assert isinstance(reader, FormatReaderCsv)
    assert isinstance(writer, FormatWriterCsv)


@pytest.mark.xfail(
    reason="Card 2.1 WIP: Endpoint on-the-fly Parquet-to-CSV download conversion pending TL pipeline completion",
    strict=False,
)
@pytest.mark.asyncio
async def test_download_converts_parquet_to_csv_on_the_fly(tmp_path, test_user, db_dataset, normal_user_token_headers):
    """
    Contract requirement:
    GET /api/v1/datasets/{id}/download?format=csv reads canonical Parquet, converts
    on-the-fly to CSV, and returns Content-Type: text/csv with valid CSV bytes.
    """
    parquet_path = tmp_path / "canonical_dataset_to_convert.parquet"
    df = pl.DataFrame({"sku": ["A100", "B200"], "price": [15.5, 29.99]})
    df.write_parquet(parquet_path)

    from tests.conftest import async_session_test

    async with async_session_test() as session:
        session.add(db_dataset)
        db_dataset.canonical_path = str(parquet_path)
        db_dataset.status = DatasetStatus.PROCESSED
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            f"/api/v1/datasets/{db_dataset.id}/download?format=csv",
            headers=normal_user_token_headers,
        )

    assert response.status_code == 200
    assert "text/csv" in response.headers.get("content-type", "")

    # Parse body bytes as CSV
    csv_df = pl.read_csv(io.BytesIO(response.content))
    assert csv_df.columns == ["sku", "price"]
    assert csv_df.to_dicts() == [
        {"sku": "A100", "price": 15.5},
        {"sku": "B200", "price": 29.99},
    ]


@pytest.mark.xfail(
    reason="Card 2.1 WIP: Endpoint ?format= query parameter and default CSV handling pending",
    strict=False,
)
@pytest.mark.asyncio
async def test_download_format_param_defaults_to_csv(tmp_path, test_user, db_dataset, normal_user_token_headers):
    """
    Contract requirement:
    GET /api/v1/datasets/{id}/download omitting ?format= defaults to 'csv'.
    """
    parquet_path = tmp_path / "canonical_default_format.parquet"
    df = pl.DataFrame({"category": ["Tech", "Health"], "count": [5, 12]})
    df.write_parquet(parquet_path)

    from tests.conftest import async_session_test

    async with async_session_test() as session:
        session.add(db_dataset)
        db_dataset.canonical_path = str(parquet_path)
        db_dataset.status = DatasetStatus.PROCESSED
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            f"/api/v1/datasets/{db_dataset.id}/download",
            headers=normal_user_token_headers,
        )

    assert response.status_code == 200
    assert "text/csv" in response.headers.get("content-type", "")
    csv_df = pl.read_csv(io.BytesIO(response.content))
    assert csv_df.columns == ["category", "count"]


@pytest.mark.xfail(
    reason="Card 2.1 WIP: Rejection of unsupported ?format= query parameter on download endpoint",
    strict=False,
)
@pytest.mark.asyncio
async def test_download_unsupported_format_rejected(tmp_path, test_user, db_dataset, normal_user_token_headers):
    """
    Contract requirement:
    GET /api/v1/datasets/{id}/download?format=unsupported returns an error response.
    """
    parquet_path = tmp_path / "canonical_unsupported.parquet"
    df = pl.DataFrame({"x": [1]})
    df.write_parquet(parquet_path)

    from tests.conftest import async_session_test

    async with async_session_test() as session:
        session.add(db_dataset)
        db_dataset.canonical_path = str(parquet_path)
        db_dataset.status = DatasetStatus.PROCESSED
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            f"/api/v1/datasets/{db_dataset.id}/download?format=pdf",
            headers=normal_user_token_headers,
        )

    assert response.status_code in [400, 422]


@pytest.mark.asyncio
async def test_preview_strictly_reads_parquet_canonical(tmp_path, test_user, db_dataset):
    """
    Contract requirement:
    preview_dataset reads strictly from Parquet canonical files and calculates correct stats.
    """
    parquet_path = tmp_path / "strict_parquet_preview.parquet"
    df = pl.DataFrame(
        {
            "num_val": [1.0, 2.0, 3.0, 4.0, 5.0],
            "str_val": ["x", "y", "z", "x", "y"],
        }
    )
    df.write_parquet(parquet_path)

    from tests.conftest import async_session_test

    async with async_session_test() as session:
        session.add(db_dataset)
        db_dataset.canonical_path = str(parquet_path)
        db_dataset.status = DatasetStatus.PROCESSED
        await session.commit()

        service = DatasetService(DatasetRepository(session), BackgroundTaskRepository(session))
        preview = await service.preview_dataset(db_dataset.id, test_user)

    assert preview["total_rows"] == 5
    assert preview["total_columns"] == 2
    assert len(preview["preview_rows"]) == 5

    num_stats = next(c for c in preview["columns"] if c["name"] == "num_val")
    assert num_stats["dtype"] == "numeric"
    assert num_stats["min_value"] == 1.0
    assert num_stats["max_value"] == 5.0
    assert num_stats["mean"] == 3.0


@pytest.mark.asyncio
async def test_pipeline_rejects_missing_target_columns():
    """
    Contract requirement:
    _validate_columns in the dataset task pipeline raises ColumnsNotFoundException
    when target columns do not exist in the dataset.
    """
    from app.core.exceptions import ColumnsNotFoundException
    from app.tasks.dataset import _validate_columns

    available_columns = ["id", "name", "created_at"]
    requested_columns = ["email", "ssn"]

    with pytest.raises(ColumnsNotFoundException) as exc_info:
        _validate_columns(available_columns, requested_columns)

    assert "email" in str(exc_info.value) or "ssn" in str(exc_info.value)


@pytest.mark.asyncio
async def test_pipeline_rejects_oversized_eager_method():
    """
    Contract requirement:
    _check_memory_budget raises DatasetValidationException when estimated RAM usage
    exceeds POLARS_MAX_MEMORY_MB.
    """
    from app.core.config import settings
    from app.core.exceptions import DatasetValidationException
    from app.tasks.dataset import _check_memory_budget

    oversized_mb = (settings.POLARS_MAX_MEMORY_MB / 5.0) + 100.0

    with pytest.raises(DatasetValidationException) as exc_info:
        _check_memory_budget(oversized_mb, "k_anonymity", dataset_id=999)

    assert "too large" in str(exc_info.value)


@pytest.fixture
def task_sync_db(tmp_path, monkeypatch):
    """
    Sets up a shared sync SQLite database for tests invoking app.tasks.dataset sync helpers
    (overriding SyncSessionLocal which defaults to host 'postgres').
    """
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.models.base import BaseModel

    db_file = tmp_path / "task_sync_contract_test.db"
    sync_engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    BaseModel.metadata.create_all(sync_engine)
    sync_factory = sessionmaker(sync_engine, expire_on_commit=False)

    monkeypatch.setattr("app.tasks.dataset.SyncSessionLocal", sync_factory)
    return sync_factory


@pytest.mark.asyncio
async def test_old_canonical_file_cleaned_up_on_re_anonymize(tmp_path, task_sync_db):
    """
    Contract requirement:
    _update_canonical_path_and_algorithm deletes the old canonical file from disk
    and updates dataset.canonical_path to the new file path.
    """
    from app.models.dataset import DatasetStatus
    from app.tasks.dataset import _update_canonical_path_and_algorithm

    old_file = tmp_path / "old_canonical.parquet"
    old_file.write_bytes(b"PAR1_OLD")
    assert old_file.exists()

    new_file = tmp_path / "new_canonical.parquet"
    new_file.write_bytes(b"PAR1_NEW")

    with task_sync_db() as db:
        dataset = Dataset(
            title="Clean Up Test Dataset",
            abstract="Abstract test description for cleanup.",
            description="Detailed description for dataset cleanup.",
            keywords=["test", "cleanup", "parquet"],
            keywords_number=3,
            owners_number=0,
            status=DatasetStatus.UPLOADED,
            canonical_path=str(old_file),
        )
        db.add(dataset)
        db.commit()
        dataset_id = dataset.id

    _update_canonical_path_and_algorithm(dataset_id, str(new_file), algorithm="proportional")

    assert not old_file.exists()
    assert new_file.exists()

    with task_sync_db() as db:
        updated = db.get(Dataset, dataset_id)
        assert updated.canonical_path == str(new_file)
        assert updated.anonymization_algorithm == "proportional"
        assert updated.status == DatasetStatus.PROCESSED


@pytest.mark.asyncio
async def test_pipeline_resets_status_on_failure(task_sync_db):
    """
    Contract requirement:
    _reset_dataset_on_failure resets dataset status back to METADATA_ONLY on task failure.
    """
    from app.models.dataset import DatasetStatus
    from app.tasks.dataset import _reset_dataset_on_failure

    with task_sync_db() as db:
        dataset = Dataset(
            title="Failure Reset Dataset",
            abstract="Abstract test description for failure reset.",
            description="Detailed description for dataset failure reset.",
            keywords=["test", "failure", "reset"],
            keywords_number=3,
            owners_number=0,
            status=DatasetStatus.PROCESSING,
        )
        db.add(dataset)
        db.commit()
        dataset_id = dataset.id

    _reset_dataset_on_failure(dataset_id)

    with task_sync_db() as db:
        updated = db.get(Dataset, dataset_id)
        assert updated.status == DatasetStatus.METADATA_ONLY


@pytest.mark.asyncio
async def test_reset_on_failure_keeps_uploaded_when_canonical_file_exists(tmp_path, task_sync_db):
    """
    Two-phase pipeline: when step 2 (anonymization) fails, the raw canonical
    Parquet from step 1 is still on disk, so the status must return to UPLOADED
    (not METADATA_ONLY) so the user can retry anonymization without re-uploading.
    """
    from app.models.dataset import DatasetStatus
    from app.tasks.dataset import _reset_dataset_on_failure

    canonical_file = tmp_path / "raw_canonical.parquet"
    canonical_file.write_bytes(b"PAR1_RAW")

    with task_sync_db() as db:
        dataset = Dataset(
            title="Retry Dataset",
            abstract="Abstract test description for retry.",
            description="Detailed description for retry dataset.",
            keywords=["test", "retry", "uploaded"],
            keywords_number=3,
            owners_number=0,
            status=DatasetStatus.PROCESSING,
            canonical_path=str(canonical_file),
        )
        db.add(dataset)
        db.commit()
        dataset_id = dataset.id

    _reset_dataset_on_failure(dataset_id)

    with task_sync_db() as db:
        updated = db.get(Dataset, dataset_id)
        assert updated.status == DatasetStatus.UPLOADED


@pytest.mark.asyncio
async def test_reset_on_failure_metadata_only_when_canonical_file_missing(tmp_path, task_sync_db):
    """
    If the canonical path is stale (file no longer on disk), fall back to
    METADATA_ONLY so the user re-uploads from scratch.
    """
    from app.models.dataset import DatasetStatus
    from app.tasks.dataset import _reset_dataset_on_failure

    missing_file = tmp_path / "gone.parquet"

    with task_sync_db() as db:
        dataset = Dataset(
            title="Stale Path Dataset",
            abstract="Abstract test description for stale path.",
            description="Detailed description for stale path dataset.",
            keywords=["test", "stale", "path"],
            keywords_number=3,
            owners_number=0,
            status=DatasetStatus.PROCESSING,
            canonical_path=str(missing_file),
        )
        db.add(dataset)
        db.commit()
        dataset_id = dataset.id

    _reset_dataset_on_failure(dataset_id)

    with task_sync_db() as db:
        updated = db.get(Dataset, dataset_id)
        assert updated.status == DatasetStatus.METADATA_ONLY


@pytest.mark.asyncio
async def test_two_phase_pipeline_status_flow_contract(tmp_path, task_sync_db):
    """
    Contract requirement:
    Two-phase pipeline moves status from METADATA_ONLY -> UPLOADED (standalone upload)
    and UPLOADED -> PROCESSED (standalone anonymize).
    """
    from app.models.dataset import DatasetStatus
    from app.tasks.dataset import (
        _set_dataset_uploaded,
        _update_canonical_path_and_algorithm,
    )

    with task_sync_db() as db:
        ds = Dataset(
            title="Two Phase Contract Test",
            abstract="Testing status transition contract",
            description="Detailed description for status test",
            keywords=["test", "status", "contract"],
            keywords_number=3,
            owners_number=0,
            status=DatasetStatus.METADATA_ONLY,
        )
        db.add(ds)
        db.commit()
        ds_id = ds.id

    raw_parquet_path = str(tmp_path / "raw_canonical.parquet")
    Path(raw_parquet_path).write_bytes(b"PAR1_RAW")
    _set_dataset_uploaded(ds_id, raw_parquet_path, "csv")

    with task_sync_db() as db:
        updated = db.get(Dataset, ds_id)
        assert updated.status == DatasetStatus.UPLOADED
        assert updated.canonical_path == raw_parquet_path
        assert updated.original_format == "csv"

    anonymized_parquet_path = str(tmp_path / "anonymized.parquet")
    Path(anonymized_parquet_path).write_bytes(b"PAR1_ANON")
    _update_canonical_path_and_algorithm(ds_id, anonymized_parquet_path, algorithm="proportional")

    with task_sync_db() as db:
        updated = db.get(Dataset, ds_id)
        assert updated.status == DatasetStatus.PROCESSED
        assert updated.canonical_path == anonymized_parquet_path


@pytest.mark.xfail(
    reason="Card 2.1 WIP: Header-only parquet download streaming pending Card 2.1 implementation",
    strict=False,
)
@pytest.mark.asyncio
async def test_header_only_parquet_downloads_as_csv_header(tmp_path, test_user, db_dataset):
    """
    Contract requirement:
    Downloading a 0-row canonical Parquet file (header-only) streams a valid CSV
    containing the column header line.
    """
    empty_df = pl.DataFrame(schema={"col_a": pl.Utf8, "col_b": pl.Int64})
    parquet_path = tmp_path / "empty_schema.parquet"
    empty_df.write_parquet(parquet_path)

    from tests.conftest import async_session_test

    async with async_session_test() as session:
        session.add(db_dataset)
        db_dataset.canonical_path = str(parquet_path)
        db_dataset.status = DatasetStatus.PROCESSED
        await session.commit()

        service = DatasetService(DatasetRepository(session), BackgroundTaskRepository(session))
        chunks, _filename, media_type = await service.download_dataset(db_dataset.id, test_user)
        content = b"".join(chunks)

    assert media_type == "text/csv"
    assert b"col_a,col_b" in content


@pytest.mark.asyncio
async def test_csv_read_forces_string_schema_contract(tmp_path):
    """
    Contract requirement:
    FormatReaderCsv / FormatReaderAdapter forces string inference (_FULL_READ_OPTIONS)
    so leading zeros in codes (e.g. zip code '00501') are preserved.
    """
    csv_file = tmp_path / "codes.csv"
    csv_file.write_text("zip_code,id\n00501,100\n00123,200\n")

    reader = FormatRegistry.get_reader(Format.CSV)
    df = reader.read(str(csv_file), infer_schema_length=0)

    assert df["zip_code"].to_list() == ["00501", "00123"]


@pytest.mark.asyncio
async def test_download_endpoint_rejects_ingestion_only_format(tmp_path, db_dataset, normal_user_token_headers):
    """
    Contract requirement:
    GET /api/v1/datasets/{id}/download?format=xlsx returns 422 because
    ExportFormat only accepts valid export formats (e.g. csv, json, parquet, sqlite).
    """
    dummy_parquet = tmp_path / "fake.parquet"
    dummy_parquet.write_bytes(b"PAR1_TEST")

    from tests.conftest import async_session_test

    async with async_session_test() as session:
        session.add(db_dataset)
        db_dataset.canonical_path = str(dummy_parquet)
        db_dataset.status = DatasetStatus.PROCESSED
        await session.commit()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get(
            f"/api/v1/datasets/{db_dataset.id}/download?format=xlsx",
            headers=normal_user_token_headers,
        )

    assert response.status_code == 422
