import pytest
from .conftest import async_session_test
from app.models.user import UserRole, User
from app.repositories.user import UserRepository


@pytest.mark.asyncio
async def test_get_by_email_returns_user(test_user):
    async with async_session_test() as session:
        repo = UserRepository(session)
        user = await repo.get_by_email("test@example.com")

    assert user is not None
    assert user.email == "test@example.com"


@pytest.mark.asyncio
async def test_get_by_email_returns_none_when_not_found():
    async with async_session_test() as session:
        repo = UserRepository(session)
        user = await repo.get_by_email("nonexistent@test.com")

    assert user is None

@pytest.mark.asyncio
async def test_activate_user(test_user):
    async with async_session_test() as session:
        repo = UserRepository(session)
        user = await session.get(User, test_user.id)
        user.is_active = False
        await session.commit()

    async with async_session_test() as session:
        repo = UserRepository(session)
        user = await session.get(User, test_user.id)
        result = await repo.activate(user)

        assert result.is_active is True
        assert result is user



@pytest.mark.asyncio
async def test_count_admins(test_user):
    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.role = UserRole.ADMIN
        await session.commit()

    async with async_session_test() as session:
        repo = UserRepository(session)
        count = await repo.count_admins()

    assert count == 1

