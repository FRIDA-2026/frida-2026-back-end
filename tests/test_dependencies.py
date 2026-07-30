import jwt
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.dependencies.auth import get_current_user
from app.api.v1.dependencies.services import get_dataset_service
from app.core.config import settings
from app.core.database import get_db
from app.core.exceptions import AuthenticationException
from app.core.security import create_access_token
from app.models.user import UserStatus
from app.services.dataset import DatasetService

from .conftest import async_session_test


@pytest.mark.asyncio
async def test_get_dataset_service_returns_instance():
    async with async_session_test() as session:
        service = get_dataset_service(session)
        assert isinstance(service, DatasetService)


@pytest.mark.asyncio
async def test_get_current_user_success(test_user):
    async with async_session_test() as session:
        token = create_access_token(subject=str(test_user.id), role=test_user.role)
        result = await get_current_user(token=token, session=session)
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
    payload = {"sub": "not-an-integer", "type": "access", "role": "CLIENT", "exp": 9999999999, "jti": "fake-uuid-123"}
    token = jwt.encode(payload, settings.ACCESS_TOKEN_SECRET_KEY, algorithm=settings.ALGORITHM)
    async with async_session_test() as session:
        with pytest.raises(AuthenticationException) as exc:
            await get_current_user(token=token, session=session)
        assert exc.value.message == "Could not validate credentials"
