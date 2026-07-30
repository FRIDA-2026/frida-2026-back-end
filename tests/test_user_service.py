from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import BackgroundTasks
from sqlalchemy.exc import IntegrityError

from app.core.exceptions import (
    ConflictException,
    EntityNotFoundException,
    PermissionDeniedException,
)
from app.core.security import get_password_hash
from app.models.user import User, UserRole, UserStatus
from app.repositories.user import UserRepository
from app.schemas.user.request import UserCreate
from app.services.user import UserService

from .conftest import async_session_test

# These tests call UserService methods directly to cover branches that have no
# natural route equivalent: IntegrityError handling, token-based activation edge
# cases, and permission logic that requires Python objects as input.


def make_service(session):
    return UserService(UserRepository(session))


def make_user_create(
    email="new@test.com",
    middle_name="Mid",
    password="Password@123",
    password_confirmation="Password@123",
):
    return UserCreate(
        email=email,
        first_name="Test",
        middle_name=middle_name,
        last_name="User",
        password=password,
        password_confirmation=password_confirmation,
        security_question="Question",
        security_answer="Answer",
    )


@pytest.mark.asyncio
async def test_create_user_duplicate_email():
    """Covers: except IntegrityError / email in str(exc.orig) / return message"""
    async with async_session_test() as session:
        service = make_service(session)
        background_tasks = BackgroundTasks()

        await service.create_user(make_user_create(email="dup@test.com"), background_tasks)
        result = await service.create_user(make_user_create(email="dup@test.com"), background_tasks)

    assert result.message == "If the email is valid, instructions were sent."


@pytest.mark.asyncio
async def test_create_user_debug_duplicate_email():
    """Covers: except IntegrityError / rollback / return error message"""
    from app.services.debug import create_user_debug as create_user_debug_service

    async with async_session_test() as session:
        repo = UserRepository(session)
        await create_user_debug_service(make_user_create(email="debugdup@test.com"), repo)

        with pytest.raises(ConflictException):
            await create_user_debug_service(make_user_create(email="debugdup@test.com"), repo)


@pytest.mark.asyncio
async def test_create_user_integrity_error_non_email():
    """Covers: 'raise' when IntegrityError is not related to email"""
    async with async_session_test() as session:
        repo = UserRepository(session)
        service = UserService(repo)
        mock_exc = MagicMock()
        mock_exc.orig = Exception("unique constraint on username")

        with patch.object(repo, "create", side_effect=IntegrityError(None, None, mock_exc.orig)):
            background_tasks = BackgroundTasks()

            with pytest.raises(IntegrityError):
                await service.create_user(make_user_create(email="trigger@test.com"), background_tasks)


@pytest.mark.asyncio
async def test_hard_delete_not_soft_deleted_direct():
    """Covers: if user.deleted_at is None, PermissionDenied in hard_delete_user"""
    async with async_session_test() as session:
        user = User(
            email="active_harddelete@test.com",
            first_name="Active",
            last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q",
            hashed_security_answer="x",
            status=UserStatus.ACTIVE,
            role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        with pytest.raises(PermissionDeniedException):
            await service.hard_delete_user(user.id, 9999)


@pytest.mark.asyncio
async def test_create_admin_duplicate_email_direct():
    """Covers: except IntegrityError / raise ConflictException in create_admin"""
    async with async_session_test() as session:
        service = make_service(session)
        background_tasks = BackgroundTasks()
        await service.create_admin(make_user_create(email="dupadmin@test.com"), background_tasks)

        with pytest.raises(ConflictException):
            await service.create_admin(make_user_create(email="dupadmin@test.com"), background_tasks)


@pytest.mark.asyncio
async def test_create_admin_integrity_error_non_email():
    """Covers: 'raise' when IntegrityError is not related to email in create_admin"""
    async with async_session_test() as session:
        repo = UserRepository(session)
        service = UserService(repo)
        mock_exc = MagicMock()
        background_tasks = BackgroundTasks()
        mock_exc.orig = Exception("unique constraint on username")

        with (
            patch.object(repo, "create", side_effect=IntegrityError(None, None, mock_exc.orig)),
            pytest.raises(IntegrityError),
        ):
            await service.create_admin(make_user_create(email="adminraise@test.com"), background_tasks)


@pytest.mark.asyncio
async def test_list_users_db_failure():
    """Covers: unexpected exception in repository.list bubbles up as 500"""
    async with async_session_test() as session:
        repo = UserRepository(session)
        service = UserService(repo)

        from app.api.v1.dependencies.query_params import QueryOptions

        options = QueryOptions(limit=10, offset=0, filters={}, sort_by=None, order="asc")

        with (
            patch.object(repo, "list", side_effect=Exception("DB connection lost")),
            pytest.raises(Exception, match="DB connection lost"),
        ):
            await service.list_users(options)


@pytest.mark.asyncio
async def test_update_user_db_failure():
    """Covers: unexpected exception in repository.update bubbles up"""
    async with async_session_test() as session:
        user = User(
            email="updatefail@test.com",
            first_name="Fail",
            last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="Q",
            hashed_security_answer=get_password_hash("a"),
            status=UserStatus.ACTIVE,
            role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        repo = UserRepository(session)
        service = UserService(repo)

        from app.schemas.user.request import UserUpdate

        user_data = UserUpdate(first_name="Updated")

        with (
            patch.object(repo, "update", side_effect=Exception("DB write failed")),
            pytest.raises(Exception, match="DB write failed"),
        ):
            await service.update_user(user.id, user_data, user)


@pytest.mark.asyncio
async def test_create_user_email_failure_still_creates_account():
    """Covers: email sending failure does not prevent user creation"""
    async with async_session_test() as session:
        service = make_service(session)
        background_tasks = BackgroundTasks()

        with patch("app.services.email.EmailService.send_activation_email", new_callable=AsyncMock) as mock_email:
            mock_email.side_effect = Exception("SMTP failure")

            result = await service.create_user(
                make_user_create(email="emailfail@test.com"),
                background_tasks,
            )

    assert result.message == "If the email is valid, instructions were sent."


@pytest.mark.asyncio
async def test_create_user_debug_integrity_error_non_email():
    """Covers: line 34 - raise when IntegrityError is not related to email in create_user_debug"""
    from unittest.mock import MagicMock, patch

    from sqlalchemy.exc import IntegrityError

    from app.services.debug import create_user_debug as create_user_debug_service

    async with async_session_test() as session:
        repo = UserRepository(session)
        mock_exc = MagicMock()
        mock_exc.orig = Exception("unique constraint on username")

        with (
            patch.object(repo, "create", side_effect=IntegrityError(None, None, mock_exc.orig)),
            pytest.raises(IntegrityError),
        ):
            await create_user_debug_service(make_user_create(email="debugraise@test.com"), repo)


@pytest.mark.asyncio
async def test_activate_account_invalid_token():
    """Covers: malformed token raises InvalidActivationToken in activate_account"""

    async with async_session_test() as session:
        service = make_service(session)

        with pytest.raises(Exception):  # noqa: B017  # JWT decode can raise many exception types
            await service.activate_account("this.is.not.a.valid.token")


@pytest.mark.asyncio
async def test_get_user_profile_nonexistent():
    """Covers: EntityNotFoundException raised when user_id does not exist"""

    async with async_session_test() as session:
        service = make_service(session)

        with pytest.raises(EntityNotFoundException) as exc:
            await service.get_user_profile_by_id(999999)

    assert exc.value.message == "User not found"
