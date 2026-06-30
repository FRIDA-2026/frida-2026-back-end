import pytest
from unittest.mock import AsyncMock, patch
from httpx import AsyncClient
from .conftest import async_session_test
from app.core.security import get_password_hash, create_verification_token
from app.models.user import UserRole, User, UserStatus
from datetime import datetime, timezone
from app.core.security import create_refresh_token
from app.core.security import create_password_reset_token
import asyncio

async def create_user(session, email: str, status: UserStatus, role: UserRole = UserRole.CLIENT, **kwargs) -> User:
    from datetime import datetime, timezone
    user = User(
        email=email,
        first_name="Test",
        last_name="User",
        hashed_password=get_password_hash("password123"),
        security_question="Question",
        hashed_security_answer=get_password_hash("answer"),
        status=status,
        role=role,
        deleted_at=datetime.now(timezone.utc) if status == UserStatus.DELETED else None,
        **kwargs
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user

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
async def test_deleted_user_cannot_resend_activation(client: AsyncClient, mock_redis):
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
async def test_logout_with_expired_token_returns_200_best_effort(client: AsyncClient, test_user, mock_redis):
    """TokenDep não valida expiração — token expirado chega na rota e logout retorna 200.
    A sessão não é invalidada pois o user_id não é extraído de um token corrompido/expirado
    sem iat, mas o comportamento da rota é 200 por design (best-effort)."""
    import jwt
    from datetime import timedelta
    from app.core.config import settings

    expired_token = jwt.encode(
        {
            "exp": int((datetime.now(timezone.utc) - timedelta(minutes=10)).timestamp()),
            "iat": int((datetime.now(timezone.utc) - timedelta(minutes=40)).timestamp()),
            "sub": str(test_user.id),
            "type": "access",
            "jti": "old-expired-uuid",
        },
        settings.ACCESS_TOKEN_SECRET_KEY,
        algorithm=settings.ALGORITHM,
    )

    logout_res = await client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {expired_token}"}
    )
    assert logout_res.status_code == 200

@pytest.mark.asyncio
async def test_logout_invalidates_refresh_token(client: AsyncClient, test_user, mock_redis):
    """Após logout com token válido, o refresh token do mesmo usuário é invalidado."""
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    data = login_res.json()
    await asyncio.sleep(1)
    await client.post(
        "/api/v1/auth/logout",
        headers={"Authorization": f"Bearer {data['access_token']}"}
    )

    refresh_res = await client.post(
        "/api/v1/auth/refresh-token",
        json={"refresh_token": data["refresh_token"]}
    )
    assert refresh_res.status_code == 401
    assert refresh_res.json()["error"]["message"] == "Token revoked"

@pytest.mark.asyncio
async def test_logout_success_invalidates_session(client: AsyncClient, test_user, mock_redis):
    """Covers: Logging out via access token revokes the entire user session."""
    
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    tokens = login_res.json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    await asyncio.sleep(1)

    logout_res = await client.post(
        "/api/v1/auth/logout",
        headers=headers
    )
    assert logout_res.status_code == 200
    assert logout_res.json()["message"] == "Successfully logged out"

    protected_res = await client.get("/api/v1/users/me", headers=headers)
    assert protected_res.status_code == 401

    refresh_res = await client.post(
        "/api/v1/auth/refresh-token",
        json={"refresh_token": tokens["refresh_token"]}
    )
    assert refresh_res.status_code == 401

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

@pytest.mark.asyncio
async def test_change_password_invalidates_old_tokens(client: AsyncClient, mock_redis):
    """Após troca de senha, access e refresh tokens antigos são rejeitados."""
    async with async_session_test() as session:
        await create_user(session, "invalidate@test.com", UserStatus.ACTIVE)

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "invalidate@test.com", "password": "password123"}
    )
    old_tokens = login_res.json()
    old_headers = {"Authorization": f"Bearer {old_tokens['access_token']}"}
    await asyncio.sleep(1)
    change_pw_res = await client.post(
        "/api/v1/users/change-password",
        json={
            "old_password": "password123",
            "new_password": "NewStrongPassword@123",
            "new_password_confirmation": "NewStrongPassword@123",
            "refresh_token": old_tokens["refresh_token"],
        },
        headers=old_headers,
    )
    assert change_pw_res.status_code == 200

    me_res = await client.get("/api/v1/users/me", headers=old_headers)
    assert me_res.status_code == 401

    refresh_res = await client.post(
        "/api/v1/auth/refresh-token",
        json={"refresh_token": old_tokens["refresh_token"]}
    )
    assert refresh_res.status_code == 401

@pytest.mark.asyncio
async def test_jwt_signature_tampering(client: AsyncClient, test_user):
    """Covers: Re-signing a token with a tampered 'sub' (User ID) using a wrong secret is rejected."""
    from app.core.config import settings
    import jwt
    
    login_res = await client.post("/api/v1/auth/login", json={"email": "test@example.com", "password": "password123"})
    valid_token = login_res.json()["access_token"]
    
    payload = jwt.decode(valid_token, options={"verify_signature": False})
    payload["sub"] = "9999" 
    
    tampered_token = jwt.encode(payload, "hacker_secret_key", algorithm=settings.ALGORITHM)
    
    response = await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {tampered_token}"})
    
    assert response.status_code == 401
    assert response.json()["error"]["message"] == "Invalid token"

@pytest.mark.asyncio
async def test_jwt_none_algorithm_rejection(client: AsyncClient):
    """Covers: tokens with alg='none' are strictly rejected by the backend."""
    import jwt
    
    tampered_token = jwt.encode(
        {"sub": "1", "type": "access", "exp": 9999999999}, 
        key="", 
        algorithm="none"
    )
    
    response = await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {tampered_token}"})
    assert response.status_code == 401

@pytest.mark.asyncio
async def test_reset_password_token_is_single_use(client: AsyncClient, mock_redis):
    email = "singleuse@test.com"
    async with async_session_test() as session:
        await create_user(session, email, UserStatus.ACTIVE)

    reset_token = create_password_reset_token(email)
    payload = {
        "token": reset_token,
        "new_password": "NewPassword@123",
        "new_password_confirmation": "NewPassword@123"
    }

    first_res = await client.post("/api/v1/users/reset-password", json=payload)
    assert first_res.status_code == 200

    second_res = await client.post("/api/v1/users/reset-password", json=payload)
    assert second_res.status_code in (400, 401)

@pytest.mark.asyncio
async def test_change_password_returned_tokens_are_valid_immediately(client: AsyncClient):
    async with async_session_test() as session:
        user = await create_user(session, "fresh_session@test.com", UserStatus.ACTIVE)

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "fresh_session@test.com", "password": "password123"}
    )
    old_tokens = login_res.json()

    change_res = await client.post(
        "/api/v1/users/change-password",
        json={
            "old_password": "password123",
            "new_password": "BrandNewPassword@123",
            "new_password_confirmation": "BrandNewPassword@123"
        },
        headers={"Authorization": f"Bearer {old_tokens['access_token']}"}
    )
    assert change_res.status_code == 200
    new_tokens = change_res.json()

    me_res = await client.get(
        "/api/v1/users/me",
        headers={"Authorization": f"Bearer {new_tokens['access_token']}"}
    )
    
    assert me_res.status_code == 200