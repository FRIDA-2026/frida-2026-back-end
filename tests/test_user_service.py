import pytest
from fastapi import BackgroundTasks

from .conftest import async_session_test
from app.core.security import get_password_hash, create_verification_token
from app.core.exceptions import (EntityNotFoundException,PermissionDeniedException,InvalidActivationToken, ConflictException)
from app.models.user import User, UserRole
from app.repositories.user import UserRepository
from app.services.user import UserService
from app.schemas.user.request import UserCreate, UserUpdate
from app.schemas.pagination import QueryOptions

from unittest.mock import patch, MagicMock
from sqlalchemy.exc import IntegrityError

# These next  tests call UserService methods directly because pytest-cov does not
# reliably track lines inside FastAPI's dependency injection chain,
# even when the routes are exercised correctly at runtime.

def make_service(session):
    return UserService(UserRepository(session))

def make_user_create(email="new@test.com", middle_name="Mid", password="password123", password_confirmation="password123"):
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

@pytest.mark.asyncio
async def test_list_users_returns_paginated_response(test_user):
    """Covers: return PaginatedResponse(...)"""
    async with async_session_test() as session:
        service = make_service(session)
        options = QueryOptions(limit=10, offset=0)
        result = await service.list_users(options)

    assert result.total >= 1
    assert isinstance(result.items, list)

@pytest.mark.asyncio
async def test_get_user_profile_not_found():
    """Covers: raise EntityNotFoundException('User') in get_user_profile_by_id"""
    async with async_session_test() as session:
        service = make_service(session)

        with pytest.raises(EntityNotFoundException) as exc:
            await service.get_user_profile_by_id(999999)

    assert "User" in exc.value.message

@pytest.mark.asyncio
async def test_update_user_permission_denied(test_user):
    """Covers: raise PermissionDeniedException in update_user"""
    async with async_session_test() as session:
        other_user = User(
            email="other@test.com",
            first_name="Other",
            middle_name="User",
            last_name="Test",
            hashed_password=get_password_hash("password123"),
            security_question="Q",
            hashed_security_answer=get_password_hash("a"),
            is_active=True,
            role=UserRole.CLIENT,
        )
        session.add(other_user)
        await session.commit()
        await session.refresh(other_user)

        service = make_service(session)
        user_data = UserUpdate(first_name="Hacked")

        with pytest.raises(PermissionDeniedException):
            await service.update_user(other_user.id, user_data, test_user)


@pytest.mark.asyncio
async def test_update_user_not_found(test_user):
    """Covers: raise EntityNotFoundException('User') in update_user"""
    async with async_session_test() as session:
        service = make_service(session)
        user_data = UserUpdate(first_name="Updated")

        admin_user = await session.get(User, test_user.id)
        admin_user.role = UserRole.ADMIN
        await session.commit()

        with pytest.raises(EntityNotFoundException):
            await service.update_user(999999, user_data, admin_user)


@pytest.mark.asyncio
async def test_update_user_success(test_user):
    """Covers: commit / refresh / return updated_user"""
    async with async_session_test() as session:
        service = make_service(session)
        user_data = UserUpdate(first_name="Updated")
        result = await service.update_user(test_user.id, user_data, test_user)

    assert result.first_name == "Updated"

@pytest.mark.asyncio
async def test_create_user_success():
    """Covers: commit / refresh / _send_activation_email / return message"""
    async with async_session_test() as session:
        service = make_service(session)
        background_tasks = BackgroundTasks()
        result = await service.create_user(make_user_create(), background_tasks)

    assert result["message"] == "If the email is valid, instructions were sent."


@pytest.mark.asyncio
async def test_create_user_without_middle_name():
    """Covers: middle_name = None branch"""
    async with async_session_test() as session:
        service = make_service(session)
        background_tasks = BackgroundTasks()
        result = await service.create_user(
            make_user_create(email="nomiddle@test.com", middle_name=None),
            background_tasks
        )

    assert result["message"] == "If the email is valid, instructions were sent."


@pytest.mark.asyncio
async def test_create_user_duplicate_email():
    """Covers: except IntegrityError / email in str(exc.orig) / return message"""
    async with async_session_test() as session:
        service = make_service(session)
        background_tasks = BackgroundTasks()

        await service.create_user(make_user_create(email="dup@test.com"), background_tasks)
        result = await service.create_user(make_user_create(email="dup@test.com"), background_tasks)

    assert result["message"] == "If the email is valid, instructions were sent."

@pytest.mark.asyncio
async def test_create_user_debug_success():
    """Covers: all lines in create_user_debug success path"""
    async with async_session_test() as session:
        service = make_service(session)
        result = await service.create_user_debug(make_user_create(email="debug@test.com"))

    assert result.email == "debug@test.com"
    assert result.is_active is True

@pytest.mark.asyncio
async def test_create_user_debug_duplicate_email():
    """Covers: except IntegrityError / rollback / return error message"""
    async with async_session_test() as session:
        service = make_service(session)
        await service.create_user_debug(make_user_create(email="debugdup@test.com"))

        with pytest.raises(ConflictException):
                await service.create_user_debug(make_user_create(email="debugdup@test.com"))


@pytest.mark.asyncio
async def test_resend_activation_user_not_found():
    """Covers: not user branch → return generic_response"""
    async with async_session_test() as session:
        service = make_service(session)
        background_tasks = BackgroundTasks()
        result = await service.resend_activation("notfound@test.com", background_tasks)

    assert "message" in result


@pytest.mark.asyncio
async def test_resend_activation_user_already_active(test_user):
    """Covers: user.is_active branch → return generic_response"""
    async with async_session_test() as session:
        service = make_service(session)
        background_tasks = BackgroundTasks()
        result = await service.resend_activation(test_user.email, background_tasks)

    assert "message" in result


@pytest.mark.asyncio
async def test_resend_activation_sends_email():
    """Covers: _send_activation_email / return generic_response for inactive user"""
    async with async_session_test() as session:
        inactive_user = User(
            email="inactive@test.com",
            first_name="Inactive",
            middle_name=None,
            last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="Q",
            hashed_security_answer=get_password_hash("a"),
            is_active=False,
            role=UserRole.CLIENT,
        )
        session.add(inactive_user)
        await session.commit()

        service = make_service(session)
        background_tasks = BackgroundTasks()
        result = await service.resend_activation("inactive@test.com", background_tasks)

    assert "message" in result

@pytest.mark.asyncio
async def test_activate_account_user_not_found():
    """Covers: raise InvalidActivationToken when user not found"""
    token = create_verification_token("ghost@test.com")

    async with async_session_test() as session:
        service = make_service(session)

        with pytest.raises(InvalidActivationToken):
            await service.activate_account(token)


@pytest.mark.asyncio
async def test_activate_account_already_active(test_user):
    """Covers: if user.is_active → return already activated message"""
    token = create_verification_token(test_user.email)

    async with async_session_test() as session:
        service = make_service(session)
        result = await service.activate_account(token)

    assert result["message"] == "Account already activated."


@pytest.mark.asyncio
async def test_activate_account_success():
    """Covers: activate / commit / refresh / return success"""
    async with async_session_test() as session:
        user = User(
            email="toactivate@test.com",
            first_name="To",
            middle_name=None,
            last_name="Activate",
            hashed_password=get_password_hash("password123"),
            security_question="Q",
            hashed_security_answer=get_password_hash("a"),
            is_active=False,
            role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()

    token = create_verification_token("toactivate@test.com")

    async with async_session_test() as session:
        service = make_service(session)
        result = await service.activate_account(token)

    assert result["status"] == "success"

@pytest.mark.asyncio
async def test_promote_to_admin_user_not_found():
    """Covers: raise EntityNotFoundException in promote_to_admin"""
    async with async_session_test() as session:
        service = make_service(session)

        with pytest.raises(EntityNotFoundException):
            await service.promote_to_admin(999999)


@pytest.mark.asyncio
async def test_promote_to_admin_already_admin(test_user):
    """Covers: if user.role == UserRole.ADMIN → return already admin message"""
    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.role = UserRole.ADMIN
        await session.commit()

    async with async_session_test() as session:
        service = make_service(session)
        result = await service.promote_to_admin(test_user.id)

    assert result["message"] == "User is already admin"


@pytest.mark.asyncio
async def test_promote_to_admin_success(test_user):
    """Covers: user.role = ADMIN / commit / refresh / return success"""
    async with async_session_test() as session:
        service = make_service(session)
        result = await service.promote_to_admin(test_user.id)

    assert result["message"] == "User promoted to admin"

@pytest.mark.asyncio
async def test_demote_admin_user_not_found():
    """Covers: raise EntityNotFoundException in demote_admin"""
    async with async_session_test() as session:
        service = make_service(session)

        with pytest.raises(EntityNotFoundException):
            await service.demote_admin(999999, 1)


@pytest.mark.asyncio
async def test_demote_admin_user_not_admin(test_user):
    """Covers: if user.role != UserRole.ADMIN → return not admin message"""
    async with async_session_test() as session:
        service = make_service(session)
        result = await service.demote_admin(test_user.id, 999)

    assert result["message"] == "User is not an admin"


@pytest.mark.asyncio
async def test_demote_admin_cannot_demote_self(test_user):
    """Covers: if user.id == current_admin_id → raise PermissionDeniedException"""
    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.role = UserRole.ADMIN
        await session.commit()

    async with async_session_test() as session:
        service = make_service(session)

        with pytest.raises(PermissionDeniedException):
            await service.demote_admin(test_user.id, test_user.id)


@pytest.mark.asyncio
async def test_demote_admin_cannot_remove_last_admin(test_user):
    """Covers: if admin_count <= 1 → raise PermissionDeniedException"""
    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.role = UserRole.ADMIN
        await session.commit()

    async with async_session_test() as session:
        service = make_service(session)

        with pytest.raises(PermissionDeniedException):
            await service.demote_admin(test_user.id, 999)


@pytest.mark.asyncio
async def test_demote_admin_success(test_user):
    """Covers: user.role = CLIENT / commit / refresh / return success"""
    async with async_session_test() as session:
        second_admin = User(
            email="admin2@test.com",
            first_name="Admin",
            middle_name=None,
            last_name="Two",
            hashed_password=get_password_hash("password123"),
            security_question="Q",
            hashed_security_answer=get_password_hash("a"),
            is_active=True,
            role=UserRole.ADMIN,
        )
        user = await session.get(User, test_user.id)
        user.role = UserRole.ADMIN
        session.add(second_admin)
        await session.commit()
        await session.refresh(second_admin)

    async with async_session_test() as session:
        service = make_service(session)
        result = await service.demote_admin(second_admin.id, test_user.id)

    assert result["message"] == "Admin privileges removed"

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