import pytest
from httpx import AsyncClient

@pytest.mark.asyncio
async def test_login_success(client: AsyncClient, test_user):
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    assert "refresh_token" in data
    assert data["token_type"] == "bearer"

@pytest.mark.asyncio
async def test_login_invalid_password(client: AsyncClient, test_user):
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "wrongpassword"}
    )
    assert response.status_code == 401
    data = response.json()
    assert data["error"]["message"] == "Invalid email or password"
    assert data["error"]["code"] == "unauthorized"

@pytest.mark.asyncio
async def test_refresh_token_flow(client: AsyncClient, test_user):
    # Login to obtain refresh token
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )

    assert login_res.status_code == 200, f"Login failed: {login_res.text}"

    login_data = login_res.json()
    assert "refresh_token" in login_data, "Response missing refresh_token"

    refresh_token = login_data["refresh_token"]

    # Use refresh token to obtain new access token
    response = await client.post(
        "/api/v1/auth/refresh-token",
        json={"refresh_token": refresh_token}
    )
    assert response.status_code == 200
    assert "access_token" in response.json()

@pytest.mark.asyncio
async def test_login_swagger_access_token(client: AsyncClient, test_user):
    response = await client.post(
        "/api/v1/auth/login/access-token",
        data={
            "username": "test@example.com",
            "password": "password123"
        }
    )

    assert response.status_code == 200
    data = response.json()
    assert "access_token" in data
    assert "refresh_token" in data

