import pytest
import json
from httpx import AsyncClient
from app.core.config import settings
from unittest.mock import patch, MagicMock

@pytest.fixture
def auth_headers(test_user):
    from app.core.security import create_access_token
    token = create_access_token(
        subject=str(test_user.id), 
        role=test_user.role.value
    )
    return {"Authorization": f"Bearer {token}"}

@pytest.mark.asyncio
async def test_api_create_dataset_schema_validation(client: AsyncClient, auth_headers):
    payload = {
        "title": "Valid Title",
        "abstract": "Abstract with enough length to pass other rules...",
        "description": "Valid Description",
        "keywords": "just_one",
        "owners": json.dumps([{"first_name": "John", "last_name": "Doe"}])
    }
    
    response = await client.post(
        f"{settings.API_V1_STR}/datasets/", 
        data=payload, 
        headers=auth_headers
    )
    
    assert response.status_code == 400 
    assert response.json()["error"]["code"] == "dataset_validation_error"

@pytest.mark.asyncio
async def test_api_delete_dataset_unauthorized_password(client: AsyncClient, auth_headers):
    with patch("app.repositories.dataset.DatasetRepository.get_by_id") as mock_repo_get:
        mock_repo_get.return_value = MagicMock(uploaded_by_user_id=1, is_deleted=False)
        
        response = await client.post(
            f"{settings.API_V1_STR}/datasets/1/delete", 
            json={"password": "wrong_password_123"}, 
            headers=auth_headers
        )
        assert response.status_code == 401

@pytest.mark.asyncio
async def test_create_dataset_success(client: AsyncClient, admin_token_headers):
    with patch("app.services.dataset.validate_orcid_exists", return_value=True):
        payload = {
            "title": "Climate Change Analysis 2026",
            "abstract": "A comprehensive dataset on global warming trends.",
            "description": "Detailed satellite and ground sensor data.",
            "keywords": "climate, environment, global warming",
            "owners": json.dumps([
                {"first_name": "Alice", "last_name": "Smith", "orcid_id": "0000-0002-1825-0097"},
                {"first_name": "Bob", "last_name": "Jones", "orcid_id": None}
            ])
        }
        
        file_content = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01..."
        files = {"image_file": ("test.png", file_content, "image/png")}

        response = await client.post(
            f"{settings.API_V1_STR}/datasets/",
            data=payload,
            files=files,
            headers=admin_token_headers
        )

        assert response.status_code == 200
        content = response.json()
        assert content["title"] == payload["title"]
        assert len(content["owners"]) == 2
        assert content["image_url"] is not None
        assert "static/uploads/datasets/" in content["image_url"]

@pytest.mark.asyncio
async def test_list_datasets_visibility(client: AsyncClient, normal_user_token_headers):  
    response = await client.get(
        f"{settings.API_V1_STR}/datasets/",
        headers=normal_user_token_headers
    )
    assert response.status_code == 200
    assert response.json()["total"] == 0

@pytest.mark.asyncio
async def test_update_dataset_success(client: AsyncClient, admin_token_headers, db_dataset):
    with patch("app.services.dataset.validate_orcid_exists", return_value=True):
        update_payload = {
            "title": "Updated Title",
            "abstract": db_dataset.abstract,
            "description": db_dataset.description,
            "keywords": "updated, test, dataset",
            "owners": json.dumps([{"first_name": "Updated", "last_name": "Owner", "orcid_id": None}])
        }

        response = await client.put(
            f"{settings.API_V1_STR}/datasets/{db_dataset.id}",
            data=update_payload,
            headers=admin_token_headers
        )

        assert response.status_code == 200
        assert response.json()["title"] == "Updated Title"
        assert response.json()["owners_number"] == 1

@pytest.mark.asyncio
async def test_delete_dataset_success(client: AsyncClient, auth_headers, db_dataset):
    payload = {"password": "password123"}
    
    response = await client.post(
        f"{settings.API_V1_STR}/datasets/{db_dataset.id}/delete", 
        json=payload, 
        headers=auth_headers
    )
    
    assert response.status_code == 200
    assert response.json()["message"] == "Dataset has been disabled successfully."