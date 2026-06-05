import pytest
from unittest.mock import AsyncMock, patch
from httpx import AsyncClient
from .conftest import async_session_test
from app.core.security import get_password_hash, create_verification_token
from app.models.user import UserRole, User, UserStatus
from datetime import datetime, timezone
from app.core.security import create_refresh_token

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

@pytest.mark.asyncio
async def test_deleted_user_cannot_login(client: AsyncClient, test_user):
    from datetime import datetime, timezone
    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.deleted_at = datetime.now(timezone.utc)
        user.status = UserStatus.DELETED
        await session.commit()

    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    assert response.status_code == 401

@pytest.mark.asyncio
async def test_deleted_user_cannot_activate_account(client: AsyncClient):
    from datetime import datetime, timezone
    email = "deleted_activation@test.com"

    async with async_session_test() as session:
        user = User(
            email=email,
            first_name="Deleted",
            last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="Question",
            hashed_security_answer=get_password_hash("answer"),
            status=UserStatus.DELETED,
            role=UserRole.CLIENT,
            deleted_at=datetime.now(timezone.utc),
        )
        session.add(user)
        await session.commit()

    token = create_verification_token(email)
    response = await client.post("/api/v1/users/activate", json={"token": token})

    assert response.status_code == 401

@pytest.mark.asyncio
async def test_deleted_user_cannot_resend_activation(client: AsyncClient):
    from datetime import datetime, timezone
    email = "deleted_resend@test.com"

    async with async_session_test() as session:
        user = User(
            email=email,
            first_name="Deleted",
            last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="Question",
            hashed_security_answer=get_password_hash("answer"),
            status=UserStatus.DELETED,
            role=UserRole.CLIENT,
            deleted_at=datetime.now(timezone.utc),
        )
        session.add(user)
        await session.commit()

    response = await client.post(
        "/api/v1/users/resend-activation",
        json={"email": email}
    )
    assert response.status_code == 200
    assert "activation email" in response.json()["message"]

@pytest.mark.asyncio
async def test_login_nonexistent_email(client: AsyncClient):
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "ghost@example.com", "password": "password123"}
    )
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Invalid email or password"

@pytest.mark.asyncio
async def test_refresh_token_inactive_user(client: AsyncClient, test_user):
    from app.core.security import create_refresh_token

    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.status = UserStatus.DISABLED
        await session.commit()

    token = create_refresh_token(str(test_user.id))
    response = await client.post(
        "/api/v1/auth/refresh-token",
        json={"refresh_token": token}
    )
    assert response.status_code == 401

@pytest.mark.asyncio
async def test_login_pending_user(client: AsyncClient):
    """Covers: PENDING user cannot login → 401"""
    async with async_session_test() as session:
        user = User(
            email="pending_login@test.com",first_name="Pending",last_name="User",hashed_password=get_password_hash("password123"),
            security_question="Question",hashed_security_answer=get_password_hash("answer"),status=UserStatus.PENDING,role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
 
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "pending_login@test.com", "password": "password123"}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"
 
 
@pytest.mark.asyncio
async def test_login_disabled_user(client: AsyncClient):
    """Covers: DISABLED user cannot login, 401"""
    async with async_session_test() as session:
        user = User(
            email="disabled_login@test.com", first_name="Disabled", last_name="User", hashed_password=get_password_hash("password123"),
            security_question="Question", hashed_security_answer=get_password_hash("answer"), status=UserStatus.DISABLED, role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
 
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "disabled_login@test.com", "password": "password123"}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"
 
@pytest.mark.asyncio
async def test_refresh_token_with_access_token(client: AsyncClient, test_user):
    """Covers: using access token instead of refresh token, 401"""
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    access_token = login_res.json()["access_token"]
 
    response = await client.post(
        "/api/v1/auth/refresh-token",
        json={"refresh_token": access_token}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"
 
 
@pytest.mark.asyncio
async def test_refresh_token_invalid_token(client: AsyncClient):
    """Covers: completely invalid refresh token string , 401"""
    response = await client.post(
        "/api/v1/auth/refresh-token",
        json={"refresh_token": "this.is.invalid"}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"
 
 
@pytest.mark.asyncio
async def test_refresh_token_deleted_user(client: AsyncClient, test_user):
    """Covers: deleted user attempts to use refresh token , 401"""
 
    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.deleted_at = datetime.now(timezone.utc)
        user.status = UserStatus.DELETED
        await session.commit()
 
    token = create_refresh_token(str(test_user.id))
    response = await client.post(
        "/api/v1/auth/refresh-token",
        json={"refresh_token": token}
    )
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"

@pytest.mark.asyncio
async def test_login_pending_user_returns_descriptive_message(client: AsyncClient):
    """Covers: PENDING user receives descriptive message to check email"""
    async with async_session_test() as session:
        user = User(
            email="pending_msg@test.com",first_name="Pending",last_name="User",hashed_password=get_password_hash("password123"),
            security_question="Question",hashed_security_answer=get_password_hash("answer"),status=UserStatus.PENDING,role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()

    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "pending_msg@test.com", "password": "password123"}
    )
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Account not activated. Please check your email."

class FakeRedis:
    def __init__(self):
        self.storage = {}

    async def setex(self, name, time, value):
        self.storage[name] = value

    async def get(self, name):
        return self.storage.get(name)

@pytest.fixture
def mock_redis():
    fake_redis = FakeRedis()
    with patch("app.core.redis.redis_client.get_client", new_callable=AsyncMock) as mock_get_client:
        mock_get_client.return_value = fake_redis
        yield fake_redis

@pytest.mark.asyncio
async def test_redis_fail_open_allows_refresh(client: AsyncClient, test_user):
    """Covers: If Redis throws an error during refresh token validation, Fail-Open permits the request"""
    login_res = await client.post("/api/v1/auth/login", json={"email": "test@example.com", "password": "password123"})
    data = login_res.json()

    with patch("app.core.redis.redis_client.get_client", new_callable=AsyncMock) as mock_get_client:
        mock_redis = AsyncMock()
        mock_redis.get.side_effect = Exception("Redis connection refused")
        mock_get_client.return_value = mock_redis

        refresh_res = await client.post("/api/v1/auth/refresh-token", json={"refresh_token": data["refresh_token"]})
        
        assert refresh_res.status_code == 200
        assert "access_token" in refresh_res.json()


@pytest.mark.asyncio
async def test_logout_ignores_expired_access_token_but_revokes_refresh(client: AsyncClient, test_user, mock_redis):
    """Covers: Logout ignores already expired access tokens but still successfully revokes the refresh token"""
    from app.core.config import settings
    import jwt
    from datetime import datetime, timedelta, timezone

    login_res = await client.post("/api/v1/auth/login", json={"email": "test@example.com", "password": "password123"})
    data = login_res.json()

    expired_token = jwt.encode(
        {"exp": int((datetime.now(timezone.utc) - timedelta(minutes=10)).timestamp()), "sub": str(test_user.id), "type": "access", "jti": "old-expired-uuid"},
        settings.ACCESS_TOKEN_SECRET_KEY, algorithm=settings.ALGORITHM
    )

    logout_res = await client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {expired_token}"},
        json={"refresh_token": data["refresh_token"]}
    )
    assert logout_res.status_code == 200

    refresh_res = await client.post("/api/v1/auth/refresh-token", json={"refresh_token": data["refresh_token"]})
    assert refresh_res.status_code == 401
    assert refresh_res.json()["error"]["message"] == "Token revoked"


@pytest.mark.asyncio
async def test_refresh_token_rotation_prevents_reuse(client: AsyncClient, test_user, mock_redis):
    """Covers: Refresh Token Rotation blacklists the old refresh token, preventing reuse."""

    login_res = await client.post("/api/v1/auth/login", json={"email": "test@example.com", "password": "password123"})
    initial_refresh_token = login_res.json()["refresh_token"]

    refresh_res = await client.post("/api/v1/auth/refresh-token", json={"refresh_token": initial_refresh_token})
    assert refresh_res.status_code == 200
    
    reuse_res = await client.post("/api/v1/auth/refresh-token", json={"refresh_token": initial_refresh_token})
    
    assert reuse_res.status_code == 401
    assert reuse_res.json()["error"]["message"] == "Token revoked"