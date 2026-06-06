"""
Tests for dataset download endpoint.
Following the existing test structure from test_datasets_complete.py
"""

import pytest
import tempfile
import os
from httpx import AsyncClient

from app.core.config import settings
from app.models.dataset import Dataset, DatasetStatus
from app.repositories.dataset import DatasetRepository
from app.services.dataset import DatasetService
from app.core.exceptions import DatasetValidationException, EntityNotFoundException
from tests.conftest import async_session_test


class TestDatasetDownloadService:
    """Tests for dataset download functionality in the service layer"""

    @pytest.mark.asyncio
    async def test_download_dataset_success(self, test_user):
        """Test: Download a processed dataset successfully"""
        async with async_session_test() as session:
            # Create a processed dataset with file_path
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
                file_path="/tmp/test_download.csv"
            )
            session.add(dataset)
            await session.commit()
            await session.refresh(dataset)
            
            # Mock the Path.exists() method to return True
            from unittest.mock import patch
            with patch("pathlib.Path.exists", return_value=True):
                repo = DatasetRepository(session)
                service = DatasetService(repo)
                
                file_path, filename = await service.download_dataset(dataset.id, test_user)
                
                assert file_path == "/tmp/test_download.csv"
                assert "Download_Test_Dataset" in filename
                assert filename.endswith(".csv")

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
                file_path=None
            )
            session.add(dataset)
            await session.commit()
            
            repo = DatasetRepository(session)
            service = DatasetService(repo)
            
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
                file_path=None  # Not set until processing completes
            )
            session.add(dataset)
            await session.commit()
            
            repo = DatasetRepository(session)
            service = DatasetService(repo)
            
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
                file_path="/nonexistent/path/to/file.csv"
            )
            session.add(dataset)
            await session.commit()
            
            # Mock Path.exists() to return False
            from unittest.mock import patch
            with patch("pathlib.Path.exists", return_value=False):
                repo = DatasetRepository(session)
                service = DatasetService(repo)
                
                with pytest.raises(DatasetValidationException) as exc:
                    await service.download_dataset(dataset.id, test_user)
                
                assert "no longer available" in str(exc.value)

    @pytest.mark.asyncio
    async def test_download_dataset_not_found(self, test_user):
        """Test: 404 when dataset doesn't exist"""
        async with async_session_test() as session:
            repo = DatasetRepository(session)
            service = DatasetService(repo)
            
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
                file_path="/tmp/test.csv"
            )
            session.add(dataset)
            await session.commit()
            
            repo = DatasetRepository(session)
            service = DatasetService(repo)
            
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
                file_path="/tmp/test.csv"
            )
            session.add(dataset)
            await session.commit()
            
            from unittest.mock import patch
            with patch("pathlib.Path.exists", return_value=True):
                repo = DatasetRepository(session)
                service = DatasetService(repo)
                
                file_path, filename = await service.download_dataset(dataset.id, test_user)
                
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
        # Create a temporary CSV file
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write("col1,col2,col3\n")
            f.write("val1,val2,val3\n")
            temp_file_path = f.name
        
        try:
            async with async_session_test() as session:
                # Create a processed dataset pointing to the real temp file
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
                    file_path=temp_file_path
                )
                session.add(dataset)
                await session.commit()
                dataset_id = dataset.id
            
            response = await client.get(
                f"{settings.API_V1_STR}/datasets/{dataset_id}/download",
                headers=auth_headers
            )
            
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/csv")
            assert b"col1,col2,col3" in response.content
        finally:
            # Clean up temp file
            if os.path.exists(temp_file_path):
                os.remove(temp_file_path)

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
                file_path=None
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id
        
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/download",
            headers=auth_headers
        )
        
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
                file_path=None
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id
        
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/download",
            headers=auth_headers
        )
        
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_download_dataset_api_not_found(self, client: AsyncClient, auth_headers):
        """Test: GET /datasets/{id}/download - dataset not found"""
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/99999/download",
            headers=auth_headers
        )
        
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
                file_path="/nonexistent/path.csv"
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id
        
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/download",
            headers=auth_headers
        )
        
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
                file_path="/tmp/test.csv"
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id
        
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/download",
            headers=auth_headers
        )
        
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
                file_path="/tmp/test.csv"
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id
        
        # Make request without authentication headers
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/download"
        )
        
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
                "owners": [{"first_name": "Download", "last_name": "User"}]
            }
            
            response = await client.post(
                f"{settings.API_V1_STR}/datasets/",
                json=payload,
                headers=auth_headers
            )
            assert response.status_code == 200
            dataset_id = response.json()["id"]
        
        # 1a. Try to download metadata_only - should fail
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/download",
            headers=auth_headers
        )
        assert response.status_code == 400
        
        # 2. Update status to processing
        async with async_session_test() as session:
            dataset = await session.get(Dataset, dataset_id)
            dataset.status = DatasetStatus.PROCESSING.value
            dataset.file_path = "/tmp/temp_file.csv"
            await session.commit()
        
        # 2a. Try to download processing - should fail
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/download",
            headers=auth_headers
        )
        assert response.status_code == 400
        
        # 3. Update status to processed with real temp file
        with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
            f.write("col1,col2,col3\n")
            f.write("val1,val2,val3\n")
            temp_file_path = f.name
        
        try:
            async with async_session_test() as session:
                dataset = await session.get(Dataset, dataset_id)
                dataset.status = DatasetStatus.PROCESSED.value
                dataset.file_path = temp_file_path
                await session.commit()
            
            # 4. Now download should succeed
            response = await client.get(
                f"{settings.API_V1_STR}/datasets/{dataset_id}/download",
                headers=auth_headers
            )
            assert response.status_code == 200
            assert response.headers["content-type"].startswith("text/csv")
            assert b"col1,col2,col3" in response.content
        finally:
            if os.path.exists(temp_file_path):
                os.remove(temp_file_path)

    @pytest.mark.asyncio
    async def test_download_multiple_processed_datasets(self, client: AsyncClient, auth_headers, test_user):
        """Test: Download different processed datasets"""
        # Create multiple processed datasets
        dataset_ids = []
        temp_files = []
        
        for i in range(3):
            with tempfile.NamedTemporaryFile(mode='w', suffix='.csv', delete=False) as f:
                f.write(f"dataset{i}_col1,dataset{i}_col2\n")
                f.write(f"dataset{i}_val1,dataset{i}_val2\n")
                temp_file_path = f.name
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
                        file_path=temp_files[i]
                    )
                    session.add(ds)
                    await session.commit()
                    dataset_ids.append(ds.id)
            
            # Download each dataset
            for i, dataset_id in enumerate(dataset_ids):
                response = await client.get(
                    f"{settings.API_V1_STR}/datasets/{dataset_id}/download",
                    headers=auth_headers
                )
                assert response.status_code == 200
                assert response.headers["content-type"].startswith("text/csv")
                assert f"dataset{i}_col1".encode() in response.content
        finally:
            for temp_file in temp_files:
                if os.path.exists(temp_file):
                    os.remove(temp_file)
