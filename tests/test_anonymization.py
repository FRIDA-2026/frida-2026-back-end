import pytest
import os
import glob
from unittest.mock import patch
from app.core.config import settings

@pytest.fixture(autouse=True)
def cleanup_generated_files():
    before = set(glob.glob(str(settings.TEMP_DIR / "*")))
    yield
    after = set(glob.glob(str(settings.TEMP_DIR / "*")))
    new_files = after - before
    for f in new_files:
        try:
            if os.path.isfile(f):
                os.remove(f)
        except Exception:
            pass

@pytest.mark.asyncio
async def test_submit_anonymization_proportional(
    client, 
    test_user, 
    db_dataset, 
    normal_user_token_headers
):
    with patch("app.core.celery_app.celery_app.send_task") as mock_task:
        mock_task.return_value.id = "mock-task-id-123"
        
        file_content = b"firstname,lastname,email\njoao,silva,joao@test.com"
        files = {"file": ("test.csv", file_content, "text/csv")}
        data = {"columns": "email", "alpha": "0.5"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/proportional",
            headers=normal_user_token_headers,
            files=files,
            data=data
        )

        assert response.status_code == 200
        assert "task_id" in response.json()

@pytest.mark.asyncio
async def test_submit_anonymization_structure_aware(
    client, 
    test_user, 
    db_dataset, 
    normal_user_token_headers
):
    with patch("app.core.celery_app.celery_app.send_task") as mock_task:
        mock_task.return_value.id = "mock-task-id-456"
        
        file_content = b"firstname,lastname,cpf\njoao,silva,12345678900"
        files = {"file": ("test.csv", file_content, "text/csv")}
        data = {"columns": "cpf", "p": "3", "q": "2"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/structure-aware",
            headers=normal_user_token_headers,
            files=files,
            data=data
        )

        assert response.status_code == 200
        data_res = response.json()
        assert "task_id" in data_res

@pytest.mark.asyncio
async def test_list_algorithms(client, normal_user_token_headers):
    response = await client.get(
        "/api/v1/anonymization/algorithms",
        headers=normal_user_token_headers
    )
    assert response.status_code == 200
    data = response.json()
    names = [algo["name"] for algo in data]
    assert "proportional" in names
    assert "structure_aware" in names

@pytest.mark.asyncio
async def test_validate_config_endpoint(client, normal_user_token_headers):
    response = await client.post(
        "/api/v1/anonymization/anon/config",
        headers=normal_user_token_headers,
        json={
            "columns": ["email"],
            "algorithm": "proportional",
            "params": {"alpha": 0.8}
        }
    )
    assert response.status_code == 200
    assert response.json()["message"] == "Configuration is valid."

@pytest.mark.asyncio
async def test_validate_config_invalid_params(client, normal_user_token_headers):
    response = await client.post(
        "/api/v1/anonymization/anon/config",
        headers=normal_user_token_headers,
        json={
            "columns": ["email"],
            "algorithm": "proportional",
            "params": {"alpha": 5.0} 
        }
    )
    assert response.status_code == 400
    assert "alpha" in response.json()["error"]["details"][0]["field"]

@pytest.mark.asyncio
async def test_anonymization_unauthorized(client, db_dataset):
    response = await client.post(
        f"/api/v1/anonymization/{db_dataset.id}/proportional"
    )
    assert response.status_code == 401