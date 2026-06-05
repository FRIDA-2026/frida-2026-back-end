import pytest
from .conftest import async_session_test
from app.api.v1.dependencies.repositories import get_dataset_repository
from app.api.v1.dependencies.services import get_dataset_service
from app.services.dataset import DatasetService
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db
from app.core.security import create_access_token
from app.models.user import UserStatus
from app.api.v1.dependencies.auth import get_current_user
from app.repositories.user import UserRepository
from app.core.exceptions import AuthenticationException
import jwt
from app.core.config import settings

@pytest.mark.asyncio
async def test_get_dataset_service_returns_instance():
    async with async_session_test() as session:
        repo = get_dataset_repository(session)
        service = get_dataset_service(repo)

    assert isinstance(service, DatasetService)

@pytest.mark.asyncio
async def test_get_current_user_success(test_user):
    async with async_session_test() as session:
        repo = UserRepository(session)
        token = create_access_token(subject=str(test_user.id), role=test_user.role)

        result = await get_current_user(token=token, user_repository=repo)

    assert result.id == test_user.id
    assert result.email == test_user.email
    assert result.status == UserStatus.ACTIVE

@pytest.mark.asyncio
async def test_get_db_yields_async_session():
    gen = get_db()
    session = await gen.__anext__()

    assert isinstance(session, AsyncSession)

    await gen.aclose()

@pytest.mark.asyncio
async def test_get_current_user_invalid_sub():
    payload = {"sub": "not-an-integer","type": "access","role": "CLIENT","exp": 9999999999,"jti": "fake-uuid-123"}
    token = jwt.encode(payload, settings.ACCESS_TOKEN_SECRET_KEY, algorithm=settings.ALGORITHM)

    async with async_session_test() as session:
        repo = UserRepository(session)

        with pytest.raises(AuthenticationException) as exc:
            await get_current_user(token=token, user_repository=repo)

    assert exc.value.message == "Could not validate credentials"
