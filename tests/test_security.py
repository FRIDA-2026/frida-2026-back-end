from datetime import datetime, timedelta, timezone
from app.core.config import settings
import jwt
import pytest
from httpx import AsyncClient

@pytest.mark.asyncio
async def test_verify_token_invalid_type_via_route(client: AsyncClient, test_user):
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    refresh_token = login_res.json()["refresh_token"]

    headers = {"Authorization": f"Bearer {refresh_token}"}
    response = await client.get("/api/v1/users/me", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"

@pytest.mark.asyncio
async def test_verify_token_expired_via_route(client: AsyncClient):
    expired_token = jwt.encode(
        {
            "exp": int((datetime.now(timezone.utc) - timedelta(minutes=1)).timestamp()),
            "sub": "1",
            "type": "access"
        },
        settings.ACCESS_TOKEN_SECRET_KEY,
        algorithm=settings.ALGORITHM
    )

    headers = {"Authorization": f"Bearer {expired_token}"}
    response = await client.get("/api/v1/users/me", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


@pytest.mark.asyncio
async def test_verify_token_invalid_via_route(client: AsyncClient):
    headers = {"Authorization": f"Bearer invalid.token.here"}
    response = await client.get("/api/v1/users/me", headers=headers)

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"