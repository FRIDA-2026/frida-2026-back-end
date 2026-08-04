"""
Tests for dataset preview endpoint.
"""

import polars as pl
import pytest
from httpx import AsyncClient

from app.core.config import settings
from app.core.exceptions import DatasetValidationException, EntityNotFoundException
from app.models.dataset import Dataset, DatasetStatus
from tests.conftest import FIXTURES_DIR, async_session_test, make_dataset_service


@pytest.fixture
def preview_parquet_path(tmp_path):
    """8 rows so preview_rows (first 5) and total_rows (8) can be asserted separately.
    Includes a null in the numeric column and a repeated value in the categorical
    column so null_count/unique are non-trivial to check."""
    df = pl.DataFrame(
        {
            "age": [20, 25, 30, None, 40, 45, 50, 55],
            "city": ["A", "B", "A", "C", "B", "A", "C", "D"],
        }
    )
    path = tmp_path / "preview_sample.parquet"
    df.write_parquet(path)
    return str(path)


class TestDatasetPreviewService:
    """Tests for dataset preview functionality in the service layer"""

    @pytest.mark.asyncio
    async def test_preview_dataset_success(self, test_user, preview_parquet_path):
        """Test: Preview a processed dataset successfully"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Preview Test Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                canonical_path=preview_parquet_path,
            )
            session.add(dataset)
            await session.commit()

            service = make_dataset_service(session)
            result = await service.preview_dataset(dataset.id, test_user)

            assert result["total_rows"] == 8
            assert result["total_columns"] == 2
            assert len(result["preview_rows"]) == 5

            columns_by_name = {c["name"]: c for c in result["columns"]}

            age_stats = columns_by_name["age"]
            assert age_stats["dtype"] == "numeric"
            assert age_stats["null_count"] == 1
            assert age_stats["count"] == 7
            assert age_stats["min_value"] == 20
            assert age_stats["max_value"] == 55

            city_stats = columns_by_name["city"]
            assert city_stats["dtype"] == "categorical"
            assert city_stats["unique"] == 4
            assert city_stats["null_count"] == 0
            assert city_stats["min_value"] is None
            assert city_stats["max_value"] is None
            assert city_stats["mean"] is None

    @pytest.mark.asyncio
    async def test_preview_dataset_not_processed(self, test_user):
        """Test: Cannot preview a dataset that hasn't been processed yet"""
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
                await service.preview_dataset(dataset.id, test_user)

            assert "not been processed yet" in str(exc.value)

    @pytest.mark.asyncio
    async def test_preview_dataset_file_not_found(self, test_user):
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
                canonical_path="/nonexistent/path/to/file.parquet",
            )
            session.add(dataset)
            await session.commit()

            service = make_dataset_service(session)

            with pytest.raises(DatasetValidationException) as exc:
                await service.preview_dataset(dataset.id, test_user)

            assert "no longer available" in str(exc.value)

    @pytest.mark.asyncio
    async def test_preview_dataset_not_found(self, test_user):
        """Test: 404 when dataset doesn't exist"""
        async with async_session_test() as session:
            service = make_dataset_service(session)

            with pytest.raises(EntityNotFoundException):
                await service.preview_dataset(99999, test_user)

    @pytest.mark.asyncio
    async def test_preview_dataset_deleted(self, test_user, preview_parquet_path):
        """Test: Cannot preview a deleted dataset"""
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
                canonical_path=preview_parquet_path,
            )
            session.add(dataset)
            await session.commit()

            service = make_dataset_service(session)

            with pytest.raises(EntityNotFoundException):
                await service.preview_dataset(dataset.id, test_user)


class TestDatasetPreviewAPI:
    """Tests for dataset preview endpoint"""

    @pytest.fixture
    def auth_headers(self, test_user):
        from app.core.security import create_access_token

        token = create_access_token(subject=str(test_user.id), role=test_user.role.value)
        return {"Authorization": f"Bearer {token}"}

    @pytest.mark.asyncio
    async def test_preview_dataset_api_success(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets/{id}/preview - successful preview against the canonical Parquet file"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Preview Success Test",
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

        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/preview", headers=auth_headers)

        assert response.status_code == 200
        body = response.json()
        assert body["total_rows"] == 5
        assert body["total_columns"] == 5
        assert len(body["preview_rows"]) == 5
        assert {c["name"] for c in body["columns"]} == {"id", "name", "email", "age", "city"}

    @pytest.mark.asyncio
    async def test_preview_dataset_api_metadata_only(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets/{id}/preview - cannot preview a metadata_only dataset"""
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

        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/preview", headers=auth_headers)

        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_preview_dataset_api_not_found(self, client: AsyncClient, auth_headers):
        """Test: GET /datasets/{id}/preview - dataset not found"""
        response = await client.get(f"{settings.API_V1_STR}/datasets/99999/preview", headers=auth_headers)

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_preview_dataset_api_unauthenticated(self, client: AsyncClient, test_user):
        """Test: GET /datasets/{id}/preview - requires authentication"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Preview Auth Test",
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

        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/preview")

        assert response.status_code == 401
