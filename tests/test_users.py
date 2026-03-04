import pytest
from httpx import AsyncClient

from .conftest import async_session_test
from app.core.security import get_password_hash
from app.models.user import UserRole, User

@pytest.mark.asyncio
async def test_get_me_protected(client: AsyncClient, test_user):
    # Login
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )

    assert login_res.status_code == 200, f"Login failed: {login_res.text}"
    data = login_res.json()
    assert "access_token" in data

    token = data["access_token"]
    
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

@pytest.mark.asyncio
async def test_get_other_user_profile_forbidden(client: AsyncClient, test_user):
    # Create a second user in the database
    async with async_session_test() as session:
        other_user = User(
            email="other@example.com",
            first_name="Other",
            middle_name="User",
            last_name="Test",
            hashed_password=get_password_hash("password123"),
            security_question="Question",
            hashed_security_answer=get_password_hash("Answer"),
            is_active=True,
            role=UserRole.CLIENT,
        )
        session.add(other_user)
        await session.commit()
        await session.refresh(other_user)

    # Login with first user (test_user)
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Try to access the second user's profile (other_user.id)
    response = await client.get(f"/api/v1/users/{other_user.id}", headers=headers)

    # Should return 403 (Forbidden)
    assert response.status_code == 403
    data = response.json()
    assert data["error"]["code"] == "forbidden"