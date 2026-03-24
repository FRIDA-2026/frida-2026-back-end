import pytest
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
async def test_api_create_dataset_schema_validation(client, auth_headers):
    payload = {
        "title": "Title",
        "abstract": "Abstract...",
        "description": "Desc",
        "keywords": ["apenas_uma"],
        "owners": [{"first_name": "A", "last_name": "B"}]
    }
    response = await client.post("/api/v1/datasets/", json=payload, headers=auth_headers)
    assert response.status_code == 422

@pytest.mark.asyncio
async def test_api_delete_dataset_unauthorized_password(client, auth_headers):
    with patch("app.repositories.dataset.DatasetRepository.get_by_id") as mock_repo_get:
        mock_repo_get.return_value = MagicMock(uploaded_by_user_id=1, is_deleted=False)
        
        response = await client.post(
            "/api/v1/datasets/1/delete", 
            json={"password": "wrong_password_123"}, 
            headers=auth_headers
        )
        assert response.status_code == 401