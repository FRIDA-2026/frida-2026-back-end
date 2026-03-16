import pytest
from fastapi import BackgroundTasks

from .conftest import async_session_test
from app.core.security import get_password_hash
from app.core.exceptions import (PermissionDeniedException, ConflictException)
from app.models.user import User, UserRole, UserStatus
from app.repositories.user import UserRepository
from app.services.user import UserService
from app.schemas.user.request import UserCreate

from unittest.mock import patch, MagicMock
from sqlalchemy.exc import IntegrityError

# These tests call UserService methods directly to cover branches that have no
# natural route equivalent: IntegrityError handling, token-based activation edge
# cases, and permission logic that requires Python objects as input.

def make_service(session):
    return UserService(UserRepository(session))

def make_user_create(email="new@test.com", middle_name="Mid", password="Password@123", password_confirmation="Password@123"):
    return UserCreate(
        email=email,
        first_name="Test",
        middle_name=middle_name,
        last_name="User",
        password=password,
        password_confirmation=password_confirmation,
        security_question="Question",
        security_answer="Answer"
    )

def make_admin_user_create(email="new@test.com", role=UserRole.ADMIN):
    from app.schemas.user.request import AdminUserCreate
    return AdminUserCreate(
        email=email,
        first_name="Test",
        last_name="User",
        password="Password@123",
        password_confirmation="Password@123",
        security_question="Question",
        security_answer="Answer",
        role=role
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
                await service.create_user(
                    make_user_create(email="trigger@test.com"),
                    background_tasks
                )

@pytest.mark.asyncio
async def test_hard_delete_not_soft_deleted_direct():
    """Covers: if user.deleted_at is None, PermissionDenied in hard_delete_user"""
    async with async_session_test() as session:
        user = User(
            email="active_harddelete@test.com", first_name="Active", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.ACTIVE, role=UserRole.CLIENT,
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
        await service.create_admin(make_admin_user_create(email="dupadmin@test.com"), background_tasks)

        with pytest.raises(ConflictException):
            await service.create_admin(make_admin_user_create(email="dupadmin@test.com"), background_tasks)

@pytest.mark.asyncio
async def test_create_admin_integrity_error_non_email():
    """Covers: 'raise' when IntegrityError is not related to email in create_admin"""
    async with async_session_test() as session:
        repo = UserRepository(session)
        service = UserService(repo)
        mock_exc = MagicMock()
        mock_exc.orig = Exception("unique constraint on username")

        with patch.object(repo, "create", side_effect=IntegrityError(None, None, mock_exc.orig)):
            background_tasks = BackgroundTasks()

            with pytest.raises(IntegrityError):
                await service.create_admin(
                    make_admin_user_create(email="adminraise@test.com"),
                    background_tasks
                )