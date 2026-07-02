import pytest
from httpx import AsyncClient
from unittest.mock import patch

from app.core.config import settings
from app.models.dataset import Dataset, DatasetStatus
from app.repositories.dataset import DatasetRepository
from app.schemas.pagination import QueryOptions
from tests.conftest import async_session_test


class TestDatasetFilters:
    """Tests for dataset filtering by status"""

    @pytest.mark.asyncio
    async def test_filter_datasets_by_metadata_only_status(self, test_user):
        """Test: Filter datasets with metadata_only status"""
        async with async_session_test() as session:
            # Create datasets with different statuses
            ds_metadata = Dataset(
                title="Metadata Only Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.METADATA_ONLY.value,
            )
            
            ds_processing = Dataset(
                title="Processing Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSING.value,
            )
            
            ds_processed = Dataset(
                title="Processed Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                file_path="/tmp/test.csv"
            )
            
            session.add(ds_metadata)
            session.add(ds_processing)
            session.add(ds_processed)
            await session.commit()
            
            # Filter by metadata_only status
            repo = DatasetRepository(session)
            options = QueryOptions(limit=10, offset=0, filters={"status": "metadata_only"})
            total, items = await repo.list(options)
            
            assert total == 1
            assert len(items) == 1
            assert items[0].status == DatasetStatus.METADATA_ONLY.value
            assert items[0].title == "Metadata Only Dataset"

    @pytest.mark.asyncio
    async def test_filter_datasets_by_processing_status(self, test_user):
        """Test: Filter datasets with processing status"""
        async with async_session_test() as session:
            # Create multiple datasets
            for i in range(3):
                ds = Dataset(
                    title=f"Dataset {i}",
                    abstract="Abstract.",
                    description="Desc",
                    keywords=["a", "b", "c"],
                    keywords_number=3,
                    owners_number=0,
                    uploaded_by_user_id=test_user.id,
                    is_deleted=False,
                    status=DatasetStatus.PROCESSING.value if i < 2 else DatasetStatus.METADATA_ONLY.value,
                )
                session.add(ds)
            await session.commit()
            
            # Filter by processing status
            repo = DatasetRepository(session)
            options = QueryOptions(limit=10, offset=0, filters={"status": "processing"})
            total, items = await repo.list(options)
            
            assert total == 2
            assert len(items) == 2
            for item in items:
                assert item.status == DatasetStatus.PROCESSING.value

    @pytest.mark.asyncio
    async def test_filter_datasets_by_processed_status(self, test_user):
        """Test: Filter datasets with processed status"""
        async with async_session_test() as session:
            # Create datasets with different statuses
            for i in range(5):
                status = DatasetStatus.PROCESSED.value if i % 2 == 0 else DatasetStatus.PROCESSING.value
                ds = Dataset(
                    title=f"Dataset {i}",
                    abstract="Abstract.",
                    description="Desc",
                    keywords=["a", "b", "c"],
                    keywords_number=3,
                    owners_number=0,
                    uploaded_by_user_id=test_user.id,
                    is_deleted=False,
                    status=status,
                    file_path="/tmp/test.csv" if status == DatasetStatus.PROCESSED.value else None
                )
                session.add(ds)
            await session.commit()
            
            # Filter by processed status
            repo = DatasetRepository(session)
            options = QueryOptions(limit=10, offset=0, filters={"status": "processed"})
            total, items = await repo.list(options)
            
            assert total == 3
            assert len(items) == 3
            for item in items:
                assert item.status == DatasetStatus.PROCESSED.value
                assert item.file_path is not None

    @pytest.mark.asyncio
    async def test_filter_excludes_deleted_regardless_of_status(self, test_user):
        """Test: Deleted datasets are excluded even when filtering by status"""
        async with async_session_test() as session:
            # Create deleted dataset with processed status
            ds_deleted_processed = Dataset(
                title="Deleted Processed Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=True,
                status=DatasetStatus.PROCESSED.value,
                file_path="/tmp/test.csv"
            )
            
            # Create active processed dataset
            ds_active = Dataset(
                title="Active Processed Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                file_path="/tmp/test.csv"
            )
            
            session.add(ds_deleted_processed)
            session.add(ds_active)
            await session.commit()
            
            repo = DatasetRepository(session)
            options = QueryOptions(limit=10, offset=0, filters={"status": "processed"})
            total, items = await repo.list(options)
            
            assert total == 1
            assert items[0].is_deleted is False

    @pytest.mark.asyncio
    async def test_filter_multiple_statuses_with_other_filters(self, test_user):
        """Test: Filter by status combined with other filters like uploaded_by_user_id"""
        async with async_session_test() as session:
            # Create dataset with specific user and status
            ds = Dataset(
                title="Filtered Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
                status=DatasetStatus.PROCESSED.value,
                file_path="/tmp/test.csv"
            )
            session.add(ds)
            await session.commit()
            
            repo = DatasetRepository(session)
            options = QueryOptions(
                limit=10,
                offset=0,
                filters={
                    "status": "processed",
                    "uploaded_by_user_id": str(test_user.id)
                }
            )
            total, items = await repo.list(options)
            
            assert total == 1
            assert items[0].status == DatasetStatus.PROCESSED.value
            assert items[0].uploaded_by_user_id == test_user.id


class TestDatasetFiltersAPI:
    """Tests for API endpoints with status filters"""

    @pytest.fixture
    def auth_headers(self, test_user):
        """Auth headers for authenticated requests"""
        from app.core.security import create_access_token
        token = create_access_token(subject=str(test_user.id), role=test_user.role.value)
        return {"Authorization": f"Bearer {token}"}

    @pytest.mark.asyncio
    async def test_list_datasets_filter_by_metadata_only_api(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets?status=metadata_only"""
        async with async_session_test() as session:
            # Create datasets with different statuses
            for i in range(3):
                status = DatasetStatus.METADATA_ONLY.value if i == 0 else DatasetStatus.PROCESSING.value
                ds = Dataset(
                    title=f"Dataset {i}",
                    abstract="Abstract.",
                    description="Desc",
                    keywords=["a", "b", "c"],
                    keywords_number=3,
                    owners_number=0,
                    uploaded_by_user_id=test_user.id,
                    is_deleted=False,
                    status=status,
                )
                session.add(ds)
            await session.commit()
        
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/?status=metadata_only",
            headers=auth_headers
        )
        
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert data["items"][0]["status"] == "METADATA_ONLY"

    @pytest.mark.asyncio
    async def test_list_datasets_filter_by_processing_api(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets?status=processing"""
        async with async_session_test() as session:
            # Create datasets with different statuses
            for i in range(4):
                status = (
                    DatasetStatus.PROCESSING.value if i < 2 
                    else DatasetStatus.METADATA_ONLY.value
                )
                ds = Dataset(
                    title=f"Dataset {i}",
                    abstract="Abstract.",
                    description="Desc",
                    keywords=["a", "b", "c"],
                    keywords_number=3,
                    owners_number=0,
                    uploaded_by_user_id=test_user.id,
                    is_deleted=False,
                    status=status,
                )
                session.add(ds)
            await session.commit()
        
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/?status=processing",
            headers=auth_headers
        )
        
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 2
        for item in data["items"]:
            assert item["status"] == "PROCESSING"

    @pytest.mark.asyncio
    async def test_list_datasets_filter_by_processed_api(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets?status=processed"""
        async with async_session_test() as session:
            # Create datasets with different statuses
            for i in range(5):
                if i < 2:
                    status = DatasetStatus.PROCESSED.value
                    file_path = f"/tmp/test{i}.csv"
                else:
                    status = DatasetStatus.PROCESSING.value
                    file_path = None
                
                ds = Dataset(
                    title=f"Dataset {i}",
                    abstract="Abstract.",
                    description="Desc",
                    keywords=["a", "b", "c"],
                    keywords_number=3,
                    owners_number=0,
                    uploaded_by_user_id=test_user.id,
                    is_deleted=False,
                    status=status,
                    file_path=file_path
                )
                session.add(ds)
            await session.commit()
        
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/?status=processed",
            headers=auth_headers
        )
        
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 2
        for item in data["items"]:
            assert item["status"] == "PROCESSED"

    @pytest.mark.asyncio
    async def test_list_my_datasets_filter_by_status_api(self, client: AsyncClient, auth_headers, test_user):
        """Test: GET /datasets/me?status=metadata_only - list my datasets with filter"""
        async with async_session_test() as session:
            # Create datasets from the test user
            for i in range(2):
                status = DatasetStatus.METADATA_ONLY.value if i == 0 else DatasetStatus.PROCESSING.value
                ds = Dataset(
                    title=f"My Dataset {i}",
                    abstract="Abstract.",
                    description="Desc",
                    keywords=["a", "b", "c"],
                    keywords_number=3,
                    owners_number=0,
                    uploaded_by_user_id=test_user.id,
                    is_deleted=False,
                    status=status,
                )
                session.add(ds)
            await session.commit()
        
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/me?status=metadata_only",
            headers=auth_headers
        )
        
        assert response.status_code == 200
        data = response.json()
        assert data["total"] == 1
        assert data["items"][0]["status"] == "METADATA_ONLY"


class TestDatasetFiltersIntegration:
    """Integration tests for dataset filtering functionality"""

    @pytest.fixture
    def auth_headers(self, test_user):
        from app.core.security import create_access_token
        token = create_access_token(subject=str(test_user.id), role=test_user.role.value)
        return {"Authorization": f"Bearer {token}"}

    @pytest.mark.asyncio
    async def test_dataset_lifecycle_status_filtering(self, client: AsyncClient, auth_headers, test_user):
        """
        Test: Filter datasets at different lifecycle stages
        1. Create dataset (metadata_only)
        2. Filter and verify metadata_only
        3. Simulate processing upload (processing)
        4. Filter and verify processing
        5. Simulate processing complete (processed)
        6. Filter and verify processed
        """
        # 1. Create dataset
        with patch("app.services.dataset.validate_orcid_exists", return_value=True):
            payload = {
                "title": "Lifecycle Filter Test Dataset",
                "abstract": "Testing filter at different stages.",
                "description": "Filter lifecycle test",
                "keywords": ["lifecycle", "filter", "test"],
                "owners": [{"first_name": "Filter", "last_name": "User"}]
            }
            
            response = await client.post(
                f"{settings.API_V1_STR}/datasets/",
                json=payload,
                headers=auth_headers
            )
            assert response.status_code == 200
            dataset_id = response.json()["id"]
            assert response.json()["status"] == "METADATA_ONLY"
        
        # 2. Filter by metadata_only
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/?status=metadata_only",
            headers=auth_headers
        )
        assert response.status_code == 200
        assert any(d["id"] == dataset_id for d in response.json()["items"])
        
        # 3. Update status to processing (simulate file upload)
        async with async_session_test() as session:
            dataset = await session.get(Dataset, dataset_id)
            dataset.status = DatasetStatus.PROCESSING.value
            dataset.file_path = "/tmp/temp_file.csv"
            await session.commit()
        
        # 4. Filter by processing
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/?status=processing",
            headers=auth_headers
        )
        assert response.status_code == 200
        assert any(d["id"] == dataset_id for d in response.json()["items"])
        
        # 5. Update status to processed (simulate processing complete)
        async with async_session_test() as session:
            dataset = await session.get(Dataset, dataset_id)
            dataset.status = DatasetStatus.PROCESSED.value
            dataset.file_path = "/tmp/processed_file.csv"
            await session.commit()
        
        # 6. Filter by processed
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/?status=processed",
            headers=auth_headers
        )
        assert response.status_code == 200
        assert any(d["id"] == dataset_id for d in response.json()["items"])

    @pytest.mark.asyncio
    async def test_filter_multiple_datasets_by_status(self, client: AsyncClient, auth_headers, test_user):
        """Test: Filter multiple datasets by different statuses"""
        async with async_session_test() as session:
            # Create datasets with various statuses
            statuses = [
                DatasetStatus.METADATA_ONLY.value,
                DatasetStatus.METADATA_ONLY.value,
                DatasetStatus.PROCESSING.value,
                DatasetStatus.PROCESSING.value,
                DatasetStatus.PROCESSING.value,
                DatasetStatus.PROCESSED.value,
            ]
            
            for i, status in enumerate(statuses):
                ds = Dataset(
                    title=f"Multi Filter Dataset {i}",
                    abstract="Abstract.",
                    description="Desc",
                    keywords=["a", "b", "c"],
                    keywords_number=3,
                    owners_number=0,
                    uploaded_by_user_id=test_user.id,
                    is_deleted=False,
                    status=status,
                    file_path="/tmp/test.csv" if status == DatasetStatus.PROCESSED.value else None
                )
                session.add(ds)
            await session.commit()
        
        # Test each filter
        test_cases = [
            ("metadata_only", 2),
            ("processing", 3),
            ("processed", 1),
        ]
        
        for status, expected_count in test_cases:
            response = await client.get(
                f"{settings.API_V1_STR}/datasets/?status={status}",
                headers=auth_headers
            )
            assert response.status_code == 200
            data = response.json()
            assert data["total"] == expected_count
