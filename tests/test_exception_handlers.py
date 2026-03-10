import pytest
from httpx import AsyncClient
from app.core.exceptions import EntityNotFoundException
from app.core.exception_handlers import build_error_response
from app.main import app
from unittest.mock import MagicMock
import json

def test_build_error_response():
    response = build_error_response(400, "test message", "test_code")
    assert response.status_code == 400
    import json
    body = json.loads(response.body)
    assert body["error"]["message"] == "test message"
    assert body["error"]["code"] == "test_code"
    assert body["error"]["status"] == 400

@pytest.mark.asyncio
async def test_request_validation_error_handler(client: AsyncClient):
    response = await client.post(
        "/api/v1/auth/login",
        json={"invalid_field": "value"} 
    )

    assert response.status_code == 422
    data = response.json()
    assert data["error"]["code"] == "request_validation_error"
    assert data["error"]["message"] == "Invalid request body."

@pytest.mark.asyncio
async def test_unhandled_exception_handler(client: AsyncClient):
    handler = app.exception_handlers.get(Exception)

    mock_request = MagicMock()
    exc = RuntimeError("Unexpected error")

    response = await handler(mock_request, exc)

    assert response.status_code == 500
    body = json.loads(response.body)
    assert body["error"]["code"] == "internal_server_error"
    assert body["error"]["message"] == "Internal server error."

def test_entity_not_found_exception_message():
    exc = EntityNotFoundException("User")

    assert exc.message == "User not found"
    assert exc.code == "entity_not_found"
    assert exc.status_code == 404
