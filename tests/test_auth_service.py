import pytest
from .conftest import async_session_test
from app.models.user import User
from app.core.exceptions import AuthenticationException
from app.services.auth import AuthService
from app.repositories.user import UserRepository


# These next tests call AuthService methods directly because pytest-cov does not
# reliably track lines inside FastAPI's dependency injection chain,
# even when the routes are exercised correctly at runtime.

@pytest.mark.asyncio
async def test_authenticate_user_wrong_password_direct(test_user):
    async with async_session_test() as session:
        repo = UserRepository(session)
        service = AuthService(repo)

        with pytest.raises(AuthenticationException) as exc:
            await service.authenticate_user("test@example.com", "wrong_password")

    assert exc.value.message == "Invalid email or password"


@pytest.mark.asyncio
async def test_authenticate_user_not_found_direct():
    async with async_session_test() as session:
        repo = UserRepository(session)
        service = AuthService(repo)

        with pytest.raises(AuthenticationException) as exc:
            await service.authenticate_user("nonexistent@example.com", "password123")

    assert exc.value.message == "Invalid email or password"


@pytest.mark.asyncio
async def test_authenticate_user_inactive_direct(test_user):
    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.is_active = False
        await session.commit()

    async with async_session_test() as session:
        repo = UserRepository(session)
        service = AuthService(repo)

        with pytest.raises(AuthenticationException) as exc:
            await service.authenticate_user("test@example.com", "password123")

    assert exc.value.message == "Invalid email or password"


@pytest.mark.asyncio
async def test_authenticate_user_success_direct(test_user):
    async with async_session_test() as session:
        repo = UserRepository(session)
        service = AuthService(repo)
        result = await service.authenticate_user("test@example.com", "password123")

    assert result.access_token is not None
    assert result.refresh_token is not None
    assert result.token_type == "bearer"
    assert result.access_token_expires_in > 0
    assert result.refresh_token_expires_in > 0


@pytest.mark.asyncio
async def test_refresh_access_token_user_not_found_direct():
    from app.core.security import create_refresh_token
    token = create_refresh_token("999999")

    async with async_session_test() as session:
        repo = UserRepository(session)
        service = AuthService(repo)

        with pytest.raises(AuthenticationException) as exc:
            await service.refresh_access_token(token)

    assert exc.value.message == "Could not validate credentials"


@pytest.mark.asyncio
async def test_refresh_access_token_inactive_user_direct(test_user):
    from app.core.security import create_refresh_token
    token = create_refresh_token(str(test_user.id))

    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.is_active = False
        await session.commit()

    async with async_session_test() as session:
        repo = UserRepository(session)
        service = AuthService(repo)

        with pytest.raises(AuthenticationException) as exc:
            await service.refresh_access_token(token)

    assert exc.value.message == "Could not validate credentials"


@pytest.mark.asyncio
async def test_refresh_access_token_success_direct(test_user):
    from app.core.security import create_refresh_token
    token = create_refresh_token(str(test_user.id))

    async with async_session_test() as session:
        repo = UserRepository(session)
        service = AuthService(repo)
        result = await service.refresh_access_token(token)

    assert result.access_token is not None
    assert result.refresh_token is not None