import pytest
from httpx import AsyncClient

@pytest.mark.asyncio
async def test_get_me_protected(client: AsyncClient, test_user):
    # Login
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    token = login_res.json()["access_token"]
    
    # Request using the real ID of test_user
    headers = {"Authorization": f"Bearer {token}"}
    response = await client.get(f"/api/v1/users/{test_user.id}", headers=headers)
    
    assert response.status_code == 200
    data = response.json()
    assert data["email"] == "test@example.com"

@pytest.mark.asyncio
async def test_get_me_unauthorized(client: AsyncClient, test_user):
    # Trying to access the route with a real ID, but without Authorization header
    response = await client.get(f"/api/v1/users/{test_user.id}")
    
    # FastAPI should block before processing the route because the dependency
    # CurrentUser (which uses OAuth2PasswordBearer) will throw an exception.
    assert response.status_code == 401
    data = response.json()
    
    # As the error comes from FastAPI (OAuth2), it will be handled by StarletteHTTPException
    assert data["error"]["code"] == "http_error"
    assert data["error"]["message"] == "Not authenticated"