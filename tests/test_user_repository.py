import pytest
from .conftest import async_session_test
from app.models.user import User, UserStatus
from app.repositories.user import UserRepository

@pytest.mark.asyncio
async def test_activate_user(test_user):
    async with async_session_test() as session:
        repo = UserRepository(session)
        user = await session.get(User, test_user.id)
        user.status = UserStatus.PENDING
        await session.commit()

    async with async_session_test() as session:
        repo = UserRepository(session)
        user = await session.get(User, test_user.id)
        result = await repo.activate(user)

        assert result.status == UserStatus.ACTIVE
        assert result is user

