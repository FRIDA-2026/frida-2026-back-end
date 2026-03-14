import pytest
from fastapi import BackgroundTasks

from .conftest import async_session_test
from app.core.security import get_password_hash, create_verification_token
from app.core.exceptions import (EntityNotFoundException,PermissionDeniedException,InvalidActivationToken, ConflictException)
from app.models.user import User, UserRole, UserStatus
from app.repositories.user import UserRepository
from app.services.user import UserService
from app.services.debug import UserCreate
from app.schemas.user.request import UserCreate, UserUpdate
from app.schemas.pagination import QueryOptions

from unittest.mock import patch, MagicMock
from sqlalchemy.exc import IntegrityError

# These next  tests call UserService methods directly because pytest-cov does not
# reliably track lines inside FastAPI's dependency injection chain,
# even when the routes are exercised correctly at runtime.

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
            status=UserStatus.ACTIVE,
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
            status=UserStatus.PENDING,
            role=UserRole.CLIENT,
        )
        session.add(inactive_user)
        await session.commit()

        service = make_service(session)
        background_tasks = BackgroundTasks()
        result = await service.resend_activation("inactive@test.com", background_tasks)

    assert result.message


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
    """Covers: if if user.status == UserStatus.ACTIVE → return already activated message"""
    token = create_verification_token(test_user.email)

    async with async_session_test() as session:
        service = make_service(session)
        result = await service.activate_account(token)

    assert result.message == "Account already activated."


@pytest.mark.asyncio
async def test_activate_account_success():
    """Covers: activate / commit / refresh / return success"""
    async with async_session_test() as session:
        user = User(
            email="toactivate@test.com",
            first_name="To",
            middle_name=None,
            last_name="Activate",
            hashed_password=get_password_hash("Password@123"),
            security_question="Q",
            hashed_security_answer=get_password_hash("a"),
            status=UserStatus.PENDING,
            role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()

    token = create_verification_token("toactivate@test.com")

    async with async_session_test() as session:
        service = make_service(session)
        result = await service.activate_account(token)

    assert result.message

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
async def test_deactivate_user_not_found_direct():
    """Covers: deactivate_user EntityNotFound"""
    async with async_session_test() as session:
        service = make_service(session)
        with pytest.raises(EntityNotFoundException):
            await service.deactivate_user(9999, 1)

@pytest.mark.asyncio
async def test_deactivate_own_account_direct():
    """Covers: deactivate_user PermissionDenied own account"""
    async with async_session_test() as session:
        user = User(
            email="admin_deactivate@test.com", first_name="Admin", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.ACTIVE, role=UserRole.ADMIN,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        with pytest.raises(PermissionDeniedException):
            await service.deactivate_user(user.id, user.id)

@pytest.mark.asyncio
async def test_deactivate_already_inactive_direct():
    """Covers: deactivate_user already inactive"""
    async with async_session_test() as session:
        user = User(
            email="inactive_direct@test.com", first_name="Inactive", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.PENDING, role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        result = await service.deactivate_user(user.id, 9999)

    assert result.message == "User account is already inactive."

@pytest.mark.asyncio
async def test_soft_delete_user_not_found_direct():
    """Covers: soft_delete_user EntityNotFound"""
    async with async_session_test() as session:
        service = make_service(session)
        with pytest.raises(EntityNotFoundException):
            await service.soft_delete_user(9999, 1)

@pytest.mark.asyncio
async def test_soft_delete_own_account_direct():
    """Covers: soft_delete_user PermissionDenied own account"""
    async with async_session_test() as session:
        user = User(
            email="admin_softdelete@test.com", first_name="Admin", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.ACTIVE, role=UserRole.ADMIN,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        with pytest.raises(PermissionDeniedException):
            await service.soft_delete_user(user.id, user.id)

@pytest.mark.asyncio
async def test_soft_delete_already_deleted_direct():
    """Covers: soft_delete_user already deleted"""
    from datetime import datetime, timezone
    async with async_session_test() as session:
        user = User(
            email="already_deleted@test.com", first_name="Deleted", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.DELETED, role=UserRole.CLIENT,
            deleted_at=datetime.now(timezone.utc),
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        result = await service.soft_delete_user(user.id, 9999)

    assert result.message == "User account is already deleted."

@pytest.mark.asyncio
async def test_hard_delete_user_not_found_direct():
    """Covers: hard_delete_user EntityNotFound"""
    async with async_session_test() as session:
        service = make_service(session)
        with pytest.raises(EntityNotFoundException):
            await service.hard_delete_user(9999, 1)

@pytest.mark.asyncio
async def test_restore_user_not_found_direct():
    """Covers: restore_user EntityNotFound"""
    async with async_session_test() as session:
        service = make_service(session)
        background_tasks = BackgroundTasks()
        with pytest.raises(EntityNotFoundException):
            await service.restore_user(9999, 1, background_tasks)

@pytest.mark.asyncio
async def test_restore_user_not_deleted_direct():
    """Covers: restore_user not deleted"""
    async with async_session_test() as session:
        user = User(
            email="notdeleted@test.com", first_name="Active", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.ACTIVE, role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        background_tasks = BackgroundTasks()
        result = await service.restore_user(user.id, 9999, background_tasks)

    assert result.message == "User account is not deleted."

@pytest.mark.asyncio
async def test_restore_user_success_direct():
    """Covers: restore_user success path"""
    from datetime import datetime, timezone
    async with async_session_test() as session:
        user = User(
            email="restore_direct@test.com", first_name="Restore", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.DELETED, role=UserRole.CLIENT,
            deleted_at=datetime.now(timezone.utc),
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        background_tasks = BackgroundTasks()
        result = await service.restore_user(user.id, 9999, background_tasks)

    assert result.message == "User account restored. Activation email sent."

@pytest.mark.asyncio
async def test_deactivate_deleted_user_direct():
    """Covers: if user.deleted_at is not None , PermissionDenied in deactivate_user"""
    from datetime import datetime, timezone
    async with async_session_test() as session:
        user = User(
            email="deleted_deactivate@test.com", first_name="Deleted", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.DELETED, role=UserRole.CLIENT,
            deleted_at=datetime.now(timezone.utc),
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        with pytest.raises(PermissionDeniedException):
            await service.deactivate_user(user.id, 9999)


@pytest.mark.asyncio
async def test_deactivate_user_success_direct():
    """Covers: deactivate / commit / refresh / return success"""
    async with async_session_test() as session:
        user = User(
            email="active_deactivate@test.com", first_name="Active", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.ACTIVE, role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        result = await service.deactivate_user(user.id, 9999)

    assert result.message == "User account deactivated successfully."


@pytest.mark.asyncio
async def test_soft_delete_user_success_direct():
    """Covers: soft_delete / commit / refresh / return success"""
    async with async_session_test() as session:
        user = User(
            email="active_softdelete@test.com", first_name="Active", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.ACTIVE, role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        result = await service.soft_delete_user(user.id, 9999)

    assert result.message == "User account deleted successfully."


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
async def test_hard_delete_user_success_direct():
    """Covers: hard_delete / commit / return success"""
    from datetime import datetime, timezone
    async with async_session_test() as session:
        user = User(
            email="softdeleted_harddelete@test.com", first_name="Deleted", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.DELETED, role=UserRole.CLIENT,
            deleted_at=datetime.now(timezone.utc),
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        result = await service.hard_delete_user(user.id, 9999)

    assert result.message == "User account permanently deleted."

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

@pytest.mark.asyncio
async def test_resend_activation_deleted_user():
    """Covers:  user.status != UserStatus.PENDING , return generic message"""
    from datetime import datetime, timezone
    async with async_session_test() as session:
        user = User(
            email="deleted_resend@test.com", first_name="Deleted", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.DELETED, role=UserRole.CLIENT,
            deleted_at=datetime.now(timezone.utc),
        )
        session.add(user)
        await session.commit()

        service = make_service(session)
        background_tasks = BackgroundTasks()
        result = await service.resend_activation("deleted_resend@test.com", background_tasks)

    assert result.message == "If the account exists and is not active, a new activation email has been sent."

@pytest.mark.asyncio
async def test_activate_account_disabled_user():
    """Covers: if user.status != UserStatus.PENDING → raise InvalidActivationToken for DISABLED"""
    async with async_session_test() as session:
        user = User(
            email="disabled@test.com",
            first_name="Disabled",
            last_name="User",
            hashed_password=get_password_hash("Password@123"),
            security_question="Q",
            hashed_security_answer=get_password_hash("a"),
            status=UserStatus.DISABLED,
            role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()

    token = create_verification_token("disabled@test.com")

    async with async_session_test() as session:
        service = make_service(session)
        with pytest.raises(InvalidActivationToken):
            await service.activate_account(token)

@pytest.mark.asyncio
async def test_reactivate_user_not_found_direct():
    """Covers: reactivate_user EntityNotFound"""
    async with async_session_test() as session:
        service = make_service(session)
        background_tasks = BackgroundTasks()
        with pytest.raises(EntityNotFoundException):
            await service.reactivate_user(9999, 1, background_tasks)

@pytest.mark.asyncio
async def test_reactivate_own_account_direct():
    """Covers: reactivate_user PermissionDenied own account"""
    async with async_session_test() as session:
        user = User(
            email="admin_reactivate@test.com", first_name="Admin", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.DISABLED, role=UserRole.ADMIN,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        background_tasks = BackgroundTasks()
        with pytest.raises(PermissionDeniedException):
            await service.reactivate_user(user.id, user.id, background_tasks)

@pytest.mark.asyncio
async def test_reactivate_user_not_disabled_direct():
    """Covers: user.status != UserStatus.DISABLED → return message"""
    async with async_session_test() as session:
        user = User(
            email="active_reactivate@test.com", first_name="Active", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.ACTIVE, role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        background_tasks = BackgroundTasks()
        result = await service.reactivate_user(user.id, 9999, background_tasks)

    assert result.message == "User account is not disabled."

@pytest.mark.asyncio
async def test_reactivate_user_success_direct():
    """Covers: reactivate / commit / refresh / send email / return success"""
    async with async_session_test() as session:
        user = User(
            email="disabled_reactivate@test.com", first_name="Disabled", last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="q", hashed_security_answer="x",
            status=UserStatus.DISABLED, role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        service = make_service(session)
        background_tasks = BackgroundTasks()
        result = await service.reactivate_user(user.id, 9999, background_tasks)

    assert result.message == "User account reactivated. Activation email sent."