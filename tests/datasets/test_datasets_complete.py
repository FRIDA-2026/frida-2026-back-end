from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from httpx import AsyncClient

from app.core.config import settings
from app.core.exceptions import DatasetValidationException, EntityNotFoundException
from app.models.dataset import Dataset, Owner
from app.repositories.dataset import DatasetRepository
from app.schemas.dataset.request import DatasetCreate, OwnerCreate
from app.schemas.pagination import QueryOptions
from app.services.dataset import DatasetService
from app.services.formats.base import ExportFormat, Format
from tests.conftest import async_session_test, make_dataset_service

# ==================== REPOSITORY TESTS ====================


class TestDatasetRepository:
    @pytest.mark.asyncio
    async def test_repository_save_dataset(self, test_user):
        """Test: Save dataset on the database"""
        async with async_session_test() as session:
            repo = DatasetRepository(session)

            dataset = Dataset(
                title="Test Dataset",
                abstract="Abstract with enough content.",
                description="Description",
                keywords=["one", "two", "three"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
            )

            saved = await repo.save(dataset)
            await session.commit()

            assert saved.id is not None
            assert saved.title == "Test Dataset"

    @pytest.mark.asyncio
    async def test_repository_get_by_id(self, test_user):
        """Test: Get dataset by ID"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Fetchable Dataset",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=1,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
            )
            owner = Owner(first_name="John", last_name="Doe")
            dataset.owners.append(owner)
            session.add(dataset)
            await session.commit()

            repo = DatasetRepository(session)
            fetched = await repo.get_by_id(dataset.id)

            assert fetched is not None
            assert fetched.title == "Fetchable Dataset"
            assert len(fetched.owners) == 1

    @pytest.mark.asyncio
    async def test_repository_get_by_id_deleted(self, test_user):
        """Test: Do not return deleted dataset"""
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
            )
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        async with async_session_test() as session:
            repo = DatasetRepository(session)
            fetched = await repo.get_by_id(dataset_id)

            assert fetched is None

    @pytest.mark.asyncio
    async def test_repository_list_pagination(self, test_user):
        """Test: List with pagination"""
        async with async_session_test() as session:
            for i in range(5):
                dataset = Dataset(
                    title=f"Dataset {i}",
                    abstract="Abstract.",
                    description="Desc",
                    keywords=["a", "b", "c"],
                    keywords_number=3,
                    owners_number=0,
                    uploaded_by_user_id=test_user.id,
                    is_deleted=False,
                )
                session.add(dataset)
            await session.commit()

            repo = DatasetRepository(session)
            options = QueryOptions(limit=2, offset=0)
            total, items = await repo.list(options)

            assert total == 5
            assert len(items) == 2

    @pytest.mark.asyncio
    async def test_repository_get_owner_by_orcid(self, test_user):
        """Test: Get owner by ORCID"""
        async with async_session_test() as session:
            owner = Owner(first_name="Jane", last_name="Smith", orcid_id="0000-0001-2345-6789")
            session.add(owner)
            await session.commit()

            repo = DatasetRepository(session)
            fetched = await repo.get_owner_by_orcid("0000-0001-2345-6789")

            assert fetched is not None
            assert fetched.first_name == "Jane"

    @pytest.mark.asyncio
    async def test_repository_list_excludes_deleted(self, test_user):
        """Test: List excludes deleted datasets"""
        async with async_session_test() as session:
            for i in range(3):
                dataset = Dataset(
                    title=f"Dataset {i}",
                    abstract="Abstract.",
                    description="Desc",
                    keywords=["a", "b", "c"],
                    keywords_number=3,
                    owners_number=0,
                    uploaded_by_user_id=test_user.id,
                    is_deleted=(i == 2),
                )
                session.add(dataset)
            await session.commit()

            repo = DatasetRepository(session)
            options = QueryOptions(limit=10, offset=0)
            total, items = await repo.list(options)

            assert total == 2
            assert len(items) == 2


# ==================== SERVICE TESTS ====================


class TestDatasetService:
    @pytest.mark.asyncio
    async def test_service_create_dataset(self, test_user):
        """Test: Create dataset via service"""
        mock_repo = MagicMock()
        mock_repo.save = AsyncMock()
        mock_repo.db = AsyncMock()
        mock_repo.db.flush = AsyncMock()
        mock_repo.db.commit = AsyncMock()
        mock_repo.get_by_id = AsyncMock(
            return_value=Dataset(id=1, title="Service Test Dataset", owners_number=1, keywords_number=3)
        )
        mock_repo.get_owner_by_orcid = AsyncMock(return_value=None)

        mock_task_repo = MagicMock()
        mock_task_repo.create = AsyncMock()

        service = DatasetService(mock_repo, mock_task_repo)

        dataset_in = DatasetCreate(
            title="Service Test Dataset",
            abstract="Abstract test.",
            description="Description",
            keywords=["a", "b", "c"],
            owners=[OwnerCreate(first_name="John", last_name="Doe")],
        )

        with patch("app.services.dataset.validate_orcid_exists", return_value=True):
            result = await service.create_dataset(test_user.id, dataset_in)

        assert result.title == "Service Test Dataset"
        assert result.owners_number == 1
        assert mock_repo.save.called

    @pytest.mark.asyncio
    async def test_service_validate_orcids(self):
        """Test: Validate ORCID"""
        mock_repo = MagicMock()
        mock_task_repo = MagicMock()
        service = DatasetService(mock_repo, mock_task_repo)

        owners = [OwnerCreate(first_name="Jane", last_name="Doe", orcid_id="0000-0001-2345-6789")]

        with (
            patch("app.services.dataset.validate_orcid_exists", return_value=False),
            pytest.raises(DatasetValidationException),
        ):
            await service._validate_all_orcids(owners)

    @pytest.mark.asyncio
    async def test_service_get_dataset_success(self, test_user):
        """Test: Get dataset via service"""
        async with async_session_test() as session:
            dataset = Dataset(
                title="Service Get Test",
                abstract="Abstract.",
                description="Desc",
                keywords=["a", "b", "c"],
                keywords_number=3,
                owners_number=0,
                uploaded_by_user_id=test_user.id,
                is_deleted=False,
            )
            session.add(dataset)
            await session.commit()
            await session.refresh(dataset)

            service = make_dataset_service(session)
            result = await service.get_dataset(dataset.id, test_user)

            assert result.title == "Service Get Test"

    @pytest.mark.asyncio
    async def test_service_get_dataset_not_found(self, test_user):
        """Test: 404 when retrieving non-existent dataset"""
        async with async_session_test() as session:
            service = make_dataset_service(session)
            with pytest.raises(EntityNotFoundException):
                await service.get_dataset(99999, test_user)

    @pytest.mark.asyncio
    async def test_service_list_datasets(self, test_user):
        """Test: List datasets via service"""
        async with async_session_test() as session:
            for i in range(3):
                dataset = Dataset(
                    title=f"List Test {i}",
                    abstract="Abstract.",
                    description="Desc",
                    keywords=["a", "b", "c"],
                    keywords_number=3,
                    owners_number=0,
                    uploaded_by_user_id=test_user.id,
                    is_deleted=False,
                )
                session.add(dataset)
            await session.commit()

            service = make_dataset_service(session)

            options = QueryOptions(limit=10, offset=0)
            result = await service.list_datasets(options, test_user)

            assert result.total == 3
            assert len(result.items) == 3


# ==================== API ROUTES TESTS ====================


class TestDatasetsAPI:
    """Tests for API routes"""

    @pytest.fixture
    def auth_headers(self, test_user):
        """Headers com autenticação"""
        from app.core.security import create_access_token

        token = create_access_token(subject=str(test_user.id), role=test_user.role.value)
        return {"Authorization": f"Bearer {token}"}

    @pytest.mark.asyncio
    async def test_create_dataset_api_json(self, client: AsyncClient, auth_headers):
        """Test: POST /datasets with JSON"""
        with patch("app.services.dataset.validate_orcid_exists", return_value=True):
            payload = {
                "title": "API Test Dataset",
                "abstract": "This is a valid abstract with enough content.",
                "description": "Description",
                "keywords": ["api", "test", "dataset"],
                "owners": [{"first_name": "API", "last_name": "User"}],
            }

            response = await client.post(f"{settings.API_V1_STR}/datasets/", json=payload, headers=auth_headers)

            assert response.status_code == 200
            data = response.json()
            assert data["title"] == "API Test Dataset"
            assert data["owners_number"] == 1

    @pytest.mark.asyncio
    async def test_get_dataset_api(self, client: AsyncClient, auth_headers, db_dataset):
        """Test: GET /datasets/{id}"""
        response = await client.get(f"{settings.API_V1_STR}/datasets/{db_dataset.id}", headers=auth_headers)

        assert response.status_code == 200
        data = response.json()
        assert data["id"] == db_dataset.id
        assert data["original_format"] == "csv"

    @pytest.mark.asyncio
    async def test_get_dataset_not_found_api(self, client: AsyncClient, auth_headers):
        """Test: GET /datasets/{id} - not found"""
        response = await client.get(f"{settings.API_V1_STR}/datasets/99999", headers=auth_headers)

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_list_datasets_api(self, client: AsyncClient, auth_headers, db_dataset):
        """Test: GET /datasets"""
        response = await client.get(f"{settings.API_V1_STR}/datasets/", headers=auth_headers)

        assert response.status_code == 200
        data = response.json()
        assert data["total"] >= 1
        assert "items" in data

    @pytest.mark.asyncio
    async def test_update_dataset_api(self, client: AsyncClient, auth_headers, db_dataset):
        """Test: PUT /datasets/{id}"""
        with patch("app.services.dataset.validate_orcid_exists", return_value=True):
            payload = {
                "title": "Updated Title",
                "abstract": "Updated abstract with enough content.",
                "description": "Updated",
                "keywords": ["updated", "test", "dataset"],
                "owners": [{"first_name": "Updated", "last_name": "Owner"}],
            }

            response = await client.put(
                f"{settings.API_V1_STR}/datasets/{db_dataset.id}",
                json=payload,
                headers=auth_headers,
            )

            assert response.status_code == 200
            data = response.json()
            assert data["title"] == "Updated Title"

    @pytest.mark.asyncio
    async def test_update_deleted_dataset_returns_404(self, client: AsyncClient, auth_headers, db_dataset):
        """Test: PUT /datasets/{id} on a hard-deleted dataset returns 404"""
        # First delete the dataset
        await client.request(
            "DELETE",
            f"{settings.API_V1_STR}/datasets/{db_dataset.id}",
            json={"password": "password123"},
            headers=auth_headers,
        )

        # Now try to update it
        with patch("app.services.dataset.validate_orcid_exists", return_value=True):
            payload = {
                "title": "Should Not Update",
                "abstract": "This update should fail.",
                "description": "Should fail",
                "keywords": ["should", "not", "work"],
                "owners": [{"first_name": "No", "last_name": "One"}],
            }
            response = await client.put(
                f"{settings.API_V1_STR}/datasets/{db_dataset.id}",
                json=payload,
                headers=auth_headers,
            )
            assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_delete_dataset_api_success(self, client: AsyncClient, auth_headers, db_dataset):
        """Test: DELETE /datasets/{id} - success"""
        payload = {"password": "password123"}

        response = await client.request(
            "DELETE",
            f"{settings.API_V1_STR}/datasets/{db_dataset.id}",
            json=payload,
            headers=auth_headers,
        )

        assert response.status_code == 200

        assert "permanently deleted" in response.json()["message"]

    @pytest.mark.asyncio
    async def test_delete_dataset_api_wrong_password(self, client: AsyncClient, auth_headers, db_dataset):
        """Test: DELETE /datasets/{id} - wrong password"""
        payload = {"password": "wrong_password"}

        response = await client.request(
            "DELETE",
            f"{settings.API_V1_STR}/datasets/{db_dataset.id}",
            json=payload,
            headers=auth_headers,
        )

        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_delete_dataset_api_short_wrong_password_returns_401(
        self, client: AsyncClient, auth_headers, db_dataset
    ):
        """Test: DELETE /datasets/{id} - short password should be checked by service and return 401."""
        payload = {"password": "123"}

        response = await client.request(
            "DELETE",
            f"{settings.API_V1_STR}/datasets/{db_dataset.id}",
            json=payload,
            headers=auth_headers,
        )

        assert response.status_code == 401

    # added test to ensure that even if the file cleanup fails, the dataset deletion still returns success
    @pytest.mark.asyncio
    async def test_delete_dataset_api_success_even_if_cleanup_fails(
        self, client: AsyncClient, auth_headers, db_dataset
    ):
        """Test: DELETE /datasets/{id} returns success when post-commit file cleanup fails."""
        async with async_session_test() as session:
            dataset = await session.get(Dataset, db_dataset.id)
            dataset.image_url = "/static/uploads/datasets/failing-image.png"
            dataset.canonical_path = "C:/tmp/failing-dataset.csv"
            await session.commit()

        payload = {"password": "password123"}

        with patch(
            "app.services.dataset.DatasetService._remove_file",
            new=AsyncMock(side_effect=OSError("Permission denied")),
        ):
            response = await client.request(
                "DELETE",
                f"{settings.API_V1_STR}/datasets/{db_dataset.id}",
                json=payload,
                headers=auth_headers,
            )

        assert response.status_code == 200
        assert "permanently deleted" in response.json()["message"]

    @pytest.mark.asyncio
    async def test_upload_image_api(self, client: AsyncClient, auth_headers, db_dataset):
        """Test: POST /datasets/{id}/image"""
        image_content = b"\x89PNG\r\n\x1a\n" + b"fake_png"

        with patch("app.services.dataset.DatasetService._save_file_async"):
            response = await client.post(
                f"{settings.API_V1_STR}/datasets/{db_dataset.id}/image",
                files={"image_file": ("test.png", image_content, "image/png")},
                headers=auth_headers,
            )

            assert response.status_code == 200
            data = response.json()
            assert "image_url" in data

    @pytest.mark.asyncio
    async def test_upload_image_api_no_file(self, client: AsyncClient, auth_headers, db_dataset):
        """Test: POST /datasets/{id}/image - no file provided"""
        response = await client.post(
            f"{settings.API_V1_STR}/datasets/{db_dataset.id}/image",
            headers=auth_headers,
        )

        # Should reject with 400 (validation error), not silently accept with 200
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_create_dataset_validation_keywords(self, client: AsyncClient, auth_headers):
        """Test: Validation - insufficient keywords"""
        payload = {
            "title": "Bad Dataset",
            "abstract": "Abstract.",
            "description": "Desc",
            "keywords": ["only", "two"],
            "owners": [{"first_name": "John", "last_name": "Doe"}],
        }

        response = await client.post(f"{settings.API_V1_STR}/datasets/", json=payload, headers=auth_headers)

        assert response.status_code == 422

    @pytest.mark.asyncio
    async def test_create_dataset_validation_no_owners(self, client: AsyncClient, auth_headers):
        """Test: Validation - no owners"""
        payload = {
            "title": "Bad Dataset",
            "abstract": "Abstract.",
            "description": "Desc",
            "keywords": ["one", "two", "three"],
            "owners": [],
        }

        response = await client.post(f"{settings.API_V1_STR}/datasets/", json=payload, headers=auth_headers)

        assert response.status_code == 422


# ==================== INTEGRATION TESTS ====================


class TestDatasetsIntegration:
    """Integration tests for dataset operations"""

    @pytest.fixture
    def auth_headers(self, test_user):
        from app.core.security import create_access_token

        token = create_access_token(subject=str(test_user.id), role=test_user.role.value)
        return {"Authorization": f"Bearer {token}"}

    @pytest.mark.asyncio
    async def test_full_dataset_workflow(self, client: AsyncClient, auth_headers):
        """Test: Full dataset workflow - create, read, update, delete"""
        # 1. Create
        with patch("app.services.dataset.validate_orcid_exists", return_value=True):
            create_payload = {
                "title": "Workflow Dataset",
                "abstract": "Full workflow test.",
                "description": "Testing complete workflow",
                "keywords": ["workflow", "test", "integration"],
                "owners": [{"first_name": "Workflow", "last_name": "User"}],
            }

            response = await client.post(
                f"{settings.API_V1_STR}/datasets/",
                json=create_payload,
                headers=auth_headers,
            )
            assert response.status_code == 200
            dataset_id = response.json()["id"]

        # 2. Read
        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}", headers=auth_headers)
        assert response.status_code == 200
        assert response.json()["title"] == "Workflow Dataset"

        # 3. Update
        with patch("app.services.dataset.validate_orcid_exists", return_value=True):
            update_payload = {
                "title": "Updated Workflow Dataset",
                "abstract": "Updated abstract.",
                "description": "Updated workflow",
                "keywords": ["updated", "workflow", "test"],
                "owners": [{"first_name": "Updated", "last_name": "User"}],
            }

            response = await client.put(
                f"{settings.API_V1_STR}/datasets/{dataset_id}",
                json=update_payload,
                headers=auth_headers,
            )
            assert response.status_code == 200
            assert response.json()["title"] == "Updated Workflow Dataset"

        # 4. Delete
        response = await client.request(
            "DELETE",
            f"{settings.API_V1_STR}/datasets/{dataset_id}",
            json={"password": "password123"},
            headers=auth_headers,
        )
        assert response.status_code == 200

        # 5. Verify that it was deleted
        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}", headers=auth_headers)
        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_multiple_owners_workflow(self, client: AsyncClient, auth_headers):
        """Test: Workflow with multiple owners"""
        with patch("app.services.dataset.validate_orcid_exists", return_value=True):
            payload = {
                "title": "Multi-Owner Dataset",
                "abstract": "Dataset with multiple owners.",
                "description": "Testing multiple owners",
                "keywords": ["multi", "owner", "test"],
                "owners": [
                    {
                        "first_name": "Alice",
                        "last_name": "Smith",
                        "orcid_id": "0000-0001-2345-6789",
                    },
                    {"first_name": "Bob", "last_name": "Jones"},
                    {"first_name": "Charlie", "last_name": "Brown"},
                ],
            }

            response = await client.post(f"{settings.API_V1_STR}/datasets/", json=payload, headers=auth_headers)

            assert response.status_code == 200
            data = response.json()
            assert data["owners_number"] == 3
            assert len(data["owners"]) == 3

    @pytest.mark.asyncio
    async def test_get_dataset_formats_authenticated(self, client: AsyncClient, auth_headers):
        """Test: GET /datasets/formats - Success when authenticated"""
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/formats",
            headers=auth_headers,
        )
        assert response.status_code == 200
        data = response.json()
        assert "upload" in data
        assert "download" in data
        assert "max_file_size_bytes" in data
        assert isinstance(data["upload"], list)
        assert isinstance(data["download"], list)
        assert isinstance(data["max_file_size_bytes"], int)
        assert data["max_file_size_bytes"] == settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
        assert set(data["upload"]) == {f.value for f in Format}
        assert set(data["download"]) == {f.value for f in ExportFormat}

    @pytest.mark.asyncio
    async def test_get_dataset_formats_unauthenticated(self, client: AsyncClient):
        """Test: GET /datasets/formats - Fails when not authenticated"""
        response = await client.get(f"{settings.API_V1_STR}/datasets/formats")
        assert response.status_code == 401
