"""
Tests for dataset download endpoint.
Following the existing test structure from test_datasets_complete.py
"""

import io
import os
import tempfile
from unittest.mock import patch

import polars as pl
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import settings
from app.core.exceptions import DatasetValidationException, EntityNotFoundException
from app.main import app
from app.models.dataset import Dataset, DatasetStatus
from app.services.formats.base import ExportFormat, Format, FormatRegistry
from app.services.formats.parquet import FormatReaderParquet
from tests.conftest import FIXTURES_DIR, async_session_test, make_dataset_service


class TestDatasetDownloadService:
    """Tests for dataset download functionality in the service layer"""

    @pytest.mark.asyncio
    async def test_download_dataset_success(self, test_user):
        """Test: Download a processed dataset successfully"""
        async with async_session_test() as session:
            # Points at the committed Parquet fixture directly: download is
            # read-only, so no temp file/cleanup is needed.
            dataset = Dataset(
                title="Download Test Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()
            await session.refresh(dataset)

            service = make_dataset_service(session)

            chunks, filename, media_type = await service.download_dataset(dataset.id, test_user)
            content = b"".join(chunks)

            assert media_type == "text/csv"
            assert "Download_Test_Dataset" in filename
            assert filename.endswith(".csv")
            assert b"id,name,email,age,city" in content

    @pytest.mark.asyncio
    async def test_download_dataset_does_not_fully_materialize_dataset(self, test_user):
        """
        Regression test: download must stream the canonical Parquet through
        FormatReaderParquet.read_batches() in bounded chunks, never through
        .read() (which would load the entire dataset into memory before a
        single byte of the response goes out). If a future change reverts
        to eager loading, this test fails immediately.
        """
        async with async_session_test() as session:
            dataset = Dataset(
                title="Streaming Regression Test",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()

            service = make_dataset_service(session)

            with patch.object(
                FormatReaderParquet,
                "read",
                side_effect=AssertionError("download_dataset must not fully materialize via .read()"),
            ):
                chunks, _filename, _media_type = await service.download_dataset(dataset.id, test_user)
                content = b"".join(chunks)

            assert b"id,name,email,age,city" in content

    @pytest.mark.asyncio
    async def test_download_dataset_parquet_never_touches_format_registry(self, test_user):
        """
        Regression test: requesting ?format=parquet must be a pure file
        passthrough -- it must never call FormatReaderParquet.read() or
        .read_batches() at all, since the canonical file already is the
        requested format and there's nothing to decode or convert. If a
        future change routes this through the normal reader/writer path
        again, this test fails immediately.
        """
        async with async_session_test() as session:
            dataset = Dataset(
                title="Zero Copy Regression Test",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()

            service = make_dataset_service(session)

            with (
                patch.object(FormatReaderParquet, "read", side_effect=AssertionError("must not call .read()")),
                patch.object(
                    FormatReaderParquet,
                    "read_batches",
                    side_effect=AssertionError("must not call .read_batches()"),
                ),
            ):
                chunks, filename, media_type = await service.download_dataset(
                    dataset.id, test_user, format=ExportFormat.PARQUET
                )
                content = b"".join(chunks)

            assert media_type == "application/octet-stream"
            assert filename.endswith(".parquet")
            assert content == (FIXTURES_DIR / "sample.parquet").read_bytes()

    @pytest.mark.asyncio
    async def test_download_dataset_not_processed(self, test_user):
        """Test: Cannot download dataset that is not processed (metadata_only)"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Unprocessed Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.METADATA_ONLY.value,
                canonical_path=None,
            )
            session.add(dataset)
            await session.commit()

            service = make_dataset_service(session)

            with pytest.raises(DatasetValidationException) as exc:
                await service.download_dataset(dataset.id, test_user)

            assert "not been processed yet" in str(exc.value)

    @pytest.mark.asyncio
    async def test_download_dataset_processing_status(self, test_user):
        """Test: Cannot download dataset that is still processing"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Processing Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSING.value,
                canonical_path=None,  # Not set until processing completes
            )
            session.add(dataset)
            await session.commit()

            service = make_dataset_service(session)

            with pytest.raises(DatasetValidationException) as exc:
                await service.download_dataset(dataset.id, test_user)

            assert "not been processed yet" in str(exc.value)

    @pytest.mark.asyncio
    async def test_download_dataset_file_not_found(self, test_user):
        """Test: Error when dataset file path doesn't exist on disk"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Missing File Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path="/nonexistent/path/to/file.csv",
            )
            session.add(dataset)
            await session.commit()

            # Mock Path.exists() to return False
            from unittest.mock import patch

            with patch("pathlib.Path.exists", return_value=False):
                service = make_dataset_service(session)

                with pytest.raises(DatasetValidationException) as exc:
                    await service.download_dataset(dataset.id, test_user)

                assert "no longer available" in str(exc.value)

    @pytest.mark.asyncio
    async def test_download_dataset_not_found(self, test_user):
        """Test: 404 when dataset doesn't exist"""
        async with async_session_test() as session:
            service = make_dataset_service(session)

            with pytest.raises(EntityNotFoundException):
                await service.download_dataset(99999, test_user)

    @pytest.mark.asyncio
    async def test_download_dataset_deleted(self, test_user):
        """Test: Cannot download deleted dataset"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Deleted Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=True,
                status=DatasetStatus.PROCESSED.value,
                canonical_path="/tmp/test.csv",
            )
            session.add(dataset)
            await session.commit()

            service = make_dataset_service(session)

            with pytest.raises(EntityNotFoundException):
                await service.download_dataset(dataset.id, test_user)

    @pytest.mark.asyncio
    async def test_download_dataset_filename_generation_with_spaces(self, test_user):
        """Test: Filename generation handles spaces correctly"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Dataset With Multiple Spaces",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()

            service = make_dataset_service(session)

            _content, filename, _media_type = await service.download_dataset(dataset.id, test_user)

            assert " " not in filename
            assert "_" in filename
            assert filename == f"Dataset_With_Multiple_Spaces_{dataset.id}.csv"


class TestDatasetDownloadAPI:
    """Tests for dataset download endpoint"""

    @pytest.fixture
    def auth_headers(self, test_user):
        """Auth headers for authenticated requests"""
        from app.core.security import create_access_token

        token = create_access_token(subject=str(test_user.id), role=test_user.role.value)
        return {"Authorization": f"Bearer {token}"}

    @pytest.mark.asyncio
    async def test_download_dataset_api_success(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets/{id}/download - successful download"""
        async with async_session_test() as session:
            # Points at the committed Parquet fixture directly: download is
            # read-only, so no temp file/cleanup is needed.
            dataset = Dataset(
                title="Download Success Test",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/download", headers=auth_headers)

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        expected_disposition = f'attachment; filename="Download_Success_Test_{dataset_id}.csv"'
        assert response.headers["content-disposition"] == expected_disposition
        assert b"id,name,email,age,city" in response.content

        download_id = response.headers["x-download-job-id"]
        task_response = await client.get(f"{settings.API_V1_STR}/tasks/{download_id}", headers=auth_headers)
        assert task_response.status_code == 200
        task = task_response.json()
        assert task["status"] == "SUCCESS"
        timing = task["meta_data"]["timing"]
        assert timing["job_id"] == download_id
        assert timing["dataset_id"] == dataset_id
        assert timing["format"] == "csv"
        assert timing["bytes_sent"] == len(response.content)
        assert timing["phases"]["format_generation"]["duration_ms"] >= 0
        phase_total = sum(p["duration_ms"] for p in timing["phases"].values())
        assert abs(timing["duration_ms"] - phase_total - timing["overhead_ms"]) < 0.01

        again = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/download", headers=auth_headers)
        assert again.status_code == 200
        assert again.headers["x-download-job-id"] != download_id
        active = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/active-task", headers=auth_headers)
        assert active.json()["task_id"] is None

    @pytest.mark.asyncio
    async def test_download_dataset_api_explicit_csv_format(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets/{id}/download?format=csv - explicit format matches the default"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Explicit Format Test",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/download?format=csv", headers=auth_headers
        )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert b"id,name,email,age,city" in response.content

    @pytest.mark.asyncio
    async def test_download_dataset_api_parquet_is_zero_copy(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets/{id}/download?format=parquet - the canonical file is already
        Parquet, so this must be a byte-for-byte passthrough, not a re-serialization."""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Zero Copy Test",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/download?format=parquet", headers=auth_headers
        )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/octet-stream")
        assert response.content == (FIXTURES_DIR / "sample.parquet").read_bytes()

    @pytest.mark.asyncio
    async def test_download_dataset_api_sqlite_format(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets/{id}/download?format=sqlite - sqlite format fallback to single-shot"""
        import sqlite3

        async with async_session_test() as session:
            dataset = Dataset(
                title="Explicit Sqlite Format Test",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/download?format=sqlite", headers=auth_headers
        )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/x-sqlite3")

        conn = sqlite3.connect(":memory:")
        conn.deserialize(response.content)
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
        tables = cursor.fetchall()
        assert len(tables) == 1

        cursor.execute("SELECT COUNT(*) FROM dataset;")
        count = cursor.fetchone()[0]
        assert count > 0

    @pytest.mark.asyncio
    async def test_download_dataset_api_invalid_format_returns_422(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets/{id}/download?format=xyz - not a valid Format value at all"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Invalid Format Test",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/download?format=xyz", headers=auth_headers
        )

        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_download_dataset_api_metadata_only(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets/{id}/download - cannot download metadata_only dataset"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Metadata Only",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.METADATA_ONLY.value,
                canonical_path=None,
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/download", headers=auth_headers)

        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_download_dataset_api_processing(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets/{id}/download - cannot download processing dataset"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Processing",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSING.value,
                canonical_path=None,
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/download", headers=auth_headers)

        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_download_dataset_api_not_found(self, client: AsyncClient, auth_headers):
        """Test: GET /datasets/{id}/download - dataset not found"""
        response = await client.get(f"{settings.API_V1_STR}/datasets/99999/download", headers=auth_headers)

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_download_dataset_api_file_not_found_on_disk(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets/{id}/download - file not found on disk"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="File Not Found",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path="/nonexistent/path.csv",
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/download", headers=auth_headers)

        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_download_dataset_api_deleted(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets/{id}/download - cannot download deleted dataset"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Deleted Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=True,
                status=DatasetStatus.PROCESSED.value,
                canonical_path="/tmp/test.csv",
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/download", headers=auth_headers)

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_download_dataset_api_unauthenticated(self, client: AsyncClient, test_user):
        """Test: GET /datasets/{id}/download - requires authentication"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Download Auth Test",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path="/tmp/test.csv",
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        # Make request without authentication headers
        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/download")

        assert response.status_code == 401


class TestDatasetDownloadIntegration:
    """Integration tests for dataset download functionality"""

    @pytest.fixture
    def auth_headers(self, test_user):
        from app.core.security import create_access_token

        token = create_access_token(subject=str(test_user.id), role=test_user.role.value)
        return {"Authorization": f"Bearer {token}"}

    @pytest.mark.asyncio
    async def test_dataset_download_lifecycle(self, client: AsyncClient, auth_headers, test_user):
        """
        Test: Complete dataset download lifecycle
        1. Create dataset (metadata_only - not downloadable)
        2. Simulate processing upload (processing - still not downloadable)
        3. Simulate processing complete (processed - now downloadable)
        4. Download processed dataset successfully
        """
        from unittest.mock import patch

        # 1. Create dataset
        with patch("app.services.dataset.validate_orcid_exists", return_value=True):
            payload = {
                "title": "Download Lifecycle Test Dataset",
                "abstract": "Testing download at different stages.",
                "description": "Download lifecycle test",
                "keywords": ["download", "lifecycle", "test"],
                "owners": [{"first_name": "Download", "last_name": "User"}],
            }

            response = await client.post(f"{settings.API_V1_STR}/datasets/", json=payload, headers=auth_headers)
            assert response.status_code == 200
            dataset_id = response.json()["id"]

        # 1a. Try to download metadata_only - should fail
        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/download", headers=auth_headers)
        assert response.status_code == 400

        # 2. Update status to processing
        async with async_session_test() as session:
            dataset = await session.get(Dataset, dataset_id)
            dataset.status = DatasetStatus.PROCESSING.value
            dataset.canonical_path = "/tmp/temp_file.csv"
            await session.commit()

        # 2a. Try to download processing - should fail
        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/download", headers=auth_headers)
        assert response.status_code == 400

        # 3. Update status to processed, pointing at the committed Parquet fixture directly
        async with async_session_test() as session:
            dataset = await session.get(Dataset, dataset_id)
            dataset.status = DatasetStatus.PROCESSED.value
            dataset.canonical_path = str(FIXTURES_DIR / "sample.parquet")
            await session.commit()

        # 4. Now download should succeed
        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/download", headers=auth_headers)
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/csv")
        assert b"id,name,email,age,city" in response.content

    @pytest.mark.asyncio
    async def test_download_multiple_processed_datasets(self, client: AsyncClient, auth_headers, test_user):
        """Test: Download different processed datasets"""
        # Create multiple processed datasets
        dataset_ids = []
        temp_files = []

        for i in range(3):
            df = pl.DataFrame({f"dataset{i}_col1": [f"dataset{i}_val1"], f"dataset{i}_col2": [f"dataset{i}_val2"]})
            with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as f:
                temp_file_path = f.name
            df.write_parquet(temp_file_path)
            temp_files.append(temp_file_path)

        try:
            async with async_session_test() as session:
                for i in range(3):
                    ds = Dataset(
                        title=f"Download Multi Test {i}",
                        abstract="Abstract.",
                        description="Desc",
                        keywords=["a", "b", "c"],
                        keywords_number=3,
                        owners_number=0,
                        uploaded_by_user_id=test_user.id,
                        is_deleted=False,
                        status=DatasetStatus.PROCESSED.value,
                        canonical_path=temp_files[i],
                    )
                    session.add(ds)
                    await session.commit()
                    dataset_ids.append(ds.id)

            # Download each dataset
            for i, dataset_id in enumerate(dataset_ids):
                response = await client.get(
                    f"{settings.API_V1_STR}/datasets/{dataset_id}/download", headers=auth_headers
                )
                assert response.status_code == 200
                assert response.headers["content-type"].startswith("text/csv")
                assert f"dataset{i}_col1".encode() in response.content
        finally:
            for temp_file in temp_files:
                if os.path.exists(temp_file):
                    os.remove(temp_file)

    @pytest.mark.asyncio
    async def test_download_dataset_xlsx_service(self, test_user):
        """Test: Download a processed dataset in Excel (XLSX) format via service layer"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Excel Download Service Test",
                abstract="Abstract description text.",
                description="Testing excel export via service layer",
                keywords=["excel", "export", "service"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()

            service = make_dataset_service(session)

            chunks, filename, media_type = await service.download_dataset(
                dataset.id, test_user, format=ExportFormat.XLSX
            )
            content = b"".join(chunks)

            assert media_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
            assert filename == "Excel_Download_Service_Test_" + str(dataset.id) + ".xlsx"
            assert len(content) > 0

            # Verify it's a valid Excel workbook by reading it back with Polars
            reader = FormatRegistry.get_reader(Format.XLSX)
            df = reader.read(io.BytesIO(content))
            assert df.height > 0
            assert "name" in df.columns

    @pytest.mark.asyncio
    async def test_download_dataset_sqlite_service(self, test_user):
        """Test: Download a processed dataset in SQLite format via service layer"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="SQLite Download Service Test",
                abstract="Abstract description text.",
                description="Testing sqlite export via service layer",
                keywords=["sqlite", "export", "service"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()

            service = make_dataset_service(session)

            chunks, filename, media_type = await service.download_dataset(
                dataset.id, test_user, format=ExportFormat.SQLITE
            )
            content = b"".join(chunks)

            assert media_type == "application/x-sqlite3"
            assert filename == "SQLite_Download_Service_Test_" + str(dataset.id) + ".sqlite"
            assert len(content) > 0

            # Verify it's a valid SQLite database by reading it back
            reader = FormatRegistry.get_reader(Format.SQLITE)
            df = reader.read(io.BytesIO(content))
            assert df.height > 0
            assert "name" in df.columns

    @pytest.mark.asyncio
    async def test_download_dataset_xlsx_api(self, client: AsyncClient, test_user, normal_user_token_headers):
        """Test: GET /datasets/{id}/download?format=xlsx - API endpoint success"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Excel Download API Test",
                abstract="Abstract description text.",
                description="Testing excel export via API",
                keywords=["excel", "export", "api"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        # We must use transport=ASGITransport to handle the streaming response cleanly in AsyncClient
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as transport_client:
            response = await transport_client.get(
                f"{settings.API_V1_STR}/datasets/{dataset_id}/download?format=xlsx",
                headers=normal_user_token_headers,
            )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        assert (
            response.headers["content-disposition"]
            == f'attachment; filename="Excel_Download_API_Test_{dataset_id}.xlsx"'
        )

        # Verify content
        reader = FormatRegistry.get_reader(Format.XLSX)
        df = reader.read(io.BytesIO(response.content))
        assert df.height > 0
        assert "name" in df.columns

    @pytest.mark.asyncio
    async def test_download_dataset_sqlite_api(self, client: AsyncClient, test_user, normal_user_token_headers):
        """Test: GET /datasets/{id}/download?format=sqlite - API endpoint success"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="SQLite Download API Test",
                abstract="Abstract description text.",
                description="Testing sqlite export via API",
                keywords=["sqlite", "export", "api"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=str(FIXTURES_DIR / "sample.parquet"),
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as transport_client:
            response = await transport_client.get(
                f"{settings.API_V1_STR}/datasets/{dataset_id}/download?format=sqlite",
                headers=normal_user_token_headers,
            )

        assert response.status_code == 200
        assert response.headers["content-type"].startswith("application/x-sqlite3")
        assert (
            response.headers["content-disposition"]
            == f'attachment; filename="SQLite_Download_API_Test_{dataset_id}.sqlite"'
        )

        # Verify content
        reader = FormatRegistry.get_reader(Format.SQLITE)
        df = reader.read(io.BytesIO(response.content))
        assert df.height > 0
        assert "name" in df.columns
