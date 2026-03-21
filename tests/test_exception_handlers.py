import pytest
from httpx import AsyncClient
from app.core.exceptions import EntityNotFoundException,AppException, ConflictException
from app.main import app
from unittest.mock import MagicMock
import json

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

@pytest.mark.asyncio
async def test_http_exception_handler_404(client: AsyncClient):
    """Covers: nonexistent route returns 404 wrapped in error envelope"""
    response = await client.get("/api/v1/route-that-does-not-exist")
    assert response.status_code == 404
    data = response.json()
    assert data["error"]["code"] == "http_error"
    assert data["error"]["status"] == 404
 
@pytest.mark.asyncio
async def test_app_exception_handler(client: AsyncClient):
    """Covers: AppException is wrapped in error envelope correctly"""
    handler = app.exception_handlers.get(AppException)

    mock_request = MagicMock()
    exc = ConflictException("Conflict occurred")

    response = await handler(mock_request, exc)

    import json
    body = json.loads(response.body)
    assert response.status_code == 409
    assert body["error"]["code"] == "conflict"
    assert body["error"]["message"] == "Conflict occurred"