import asyncio
from datetime import UTC
from unittest.mock import patch

import pytest
from httpx import AsyncClient

from app.api.v1.dependencies.auth import get_current_user
from app.core.exceptions import AuthenticationException
from app.core.security import create_access_token, create_verification_token, get_password_hash
from app.models.user import User, UserRole, UserStatus

from .conftest import async_session_test

# Integration tests for the /users routes. Each test exercises a complete
# request cycle including authentication, permission checks, and response format.
# Business logic edge cases that cannot be tested via HTTP are covered in test_user_service.py.


# helpers
async def promote_to_admin(user_id: int):
    async with async_session_test() as session:
        user = await session.get(User, user_id)
        user.role = UserRole.ADMIN
        await session.commit()


async def get_auth_headers(client: AsyncClient, email: str = "test@example.com", password: str = "password123") -> dict:
    login_res = await client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login_res.status_code == 200, f"Login failed with status {login_res.status_code}: {login_res.text}"
    token = login_res.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


async def create_user(session, email: str, status: UserStatus, role: UserRole = UserRole.CLIENT, **kwargs) -> User:
    from datetime import datetime

    user = User(
        email=email,
        first_name="Test",
        last_name="User",
        hashed_password=get_password_hash("password123"),
        security_question="Question",
        hashed_security_answer=get_password_hash("answer"),
        status=status,
        role=role,
        deleted_at=datetime.now(UTC) if status == UserStatus.DELETED else None,
        **kwargs,
    )
    session.add(user)
    await session.commit()
    await session.refresh(user)
    return user


# end helpers


@pytest.mark.asyncio
async def test_get_me_protected(client: AsyncClient, test_user):
    headers = await get_auth_headers(client)
    response = await client.get("/api/v1/users/me", headers=headers)
    assert response.status_code == 200
    assert response.json()["email"] == "test@example.com"


@pytest.mark.asyncio
async def test_get_me_unauthorized(client: AsyncClient, test_user):
    response = await client.get("/api/v1/users/me")
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "http_error"
    assert response.json()["error"]["message"] == "Not authenticated"


@pytest.mark.asyncio
async def test_non_admin_cannot_get_user_by_id(client: AsyncClient, test_user):
    async with async_session_test() as session:
        other_user = await create_user(session, "other@example.com", UserStatus.ACTIVE)

    headers = await get_auth_headers(client)
    response = await client.get(f"/api/v1/users/{other_user.id}", headers=headers)
    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


@pytest.mark.asyncio
async def test_admin_can_get_user_by_id(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.get(f"/api/v1/users/{test_user.id}", headers=headers)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_user_can_update_own_profile(client: AsyncClient, test_user):
    headers = await get_auth_headers(client)
    response = await client.put(
        f"/api/v1/users/{test_user.id}", json={"first_name": "Updated", "last_name": "Name"}, headers=headers
    )
    assert response.status_code == 200
    assert response.json()["first_name"] == "Updated"


@pytest.mark.asyncio
async def test_admin_can_list_users(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.get("/api/v1/users/", headers=headers)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_client_cannot_list_users(client: AsyncClient, test_user):
    headers = await get_auth_headers(client)
    response = await client.get("/api/v1/users/", headers=headers)
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_register_user(client: AsyncClient):
    payload = {
        "email": "newuser@example.com",
        "first_name": "New",
        "middle_name": "User",
        "last_name": "Test",
        "password": "Password@123",
        "password_confirmation": "Password@123",
        "security_question": "Question",
        "security_answer": "Answer",
    }
    response = await client.post("/api/v1/users/register", json=payload)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_activate_account(client: AsyncClient):
    async with async_session_test() as session:
        await create_user(session, "inactive@test.com", UserStatus.PENDING)

    token = create_verification_token("inactive@test.com")
    response = await client.post("/api/v1/users/activate", json={"token": token})
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_admin_can_soft_delete_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        target = await create_user(session, "target@example.com", UserStatus.ACTIVE)

    headers = await get_auth_headers(client)
    response = await client.delete(f"/api/v1/users/{target.id}", headers=headers)
    assert response.status_code == 200
    assert response.json()["message"] == "User account soft deleted successfully."


@pytest.mark.asyncio
async def test_admin_cannot_soft_delete_own_account(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.delete(f"/api/v1/users/{test_user.id}", headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_admin_can_hard_delete_soft_deleted_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        target = await create_user(session, "todelete@example.com", UserStatus.DELETED)

    headers = await get_auth_headers(client)
    response = await client.delete(f"/api/v1/users/{target.id}/permanent", headers=headers)
    assert response.status_code == 200
    assert response.json()["message"] == "User account permanently deleted."


@pytest.mark.asyncio
async def test_admin_can_restore_soft_deleted_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        target = await create_user(session, "restore@example.com", UserStatus.DELETED)

    headers = await get_auth_headers(client)
    response = await client.patch(f"/api/v1/users/{target.id}/restore", headers=headers)
    assert response.status_code == 200
    assert response.json()["message"] == "User account restored. Activation email sent."


@pytest.mark.asyncio
async def test_hard_delete_user_with_owned_datasets_and_certificates(client: AsyncClient, test_user):
    """Permanently deleting a user must succeed even when they own datasets and
    certificates. The FK constraints use ON DELETE SET NULL, so the related
    rows survive with nulled user references."""
    from app.models.certificate import Certificate, CertificateStatus, CertificateType
    from app.models.dataset import Dataset, DatasetStatus

    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)

    async with async_session_test() as session:
        target = await create_user(session, "ownertodelete@example.com", UserStatus.DELETED)
        user_id = target.id

        dataset = Dataset(
            title="Dataset to orphan",
            abstract="Abstract long enough to pass validation.",
            description="Description",
            keywords=["test", "keywords", "here"],
            keywords_number=3,
            owners_number=0,
            uploaded_by_user_id=user_id,
            is_deleted=False,
            status=DatasetStatus.PROCESSED,
        )
        session.add(dataset)
        await session.flush()

        certificate = Certificate(
            dataset_id=dataset.id,
            dataset_name="Dataset to orphan",
            certificate_type=CertificateType.ANONYMIZATION,
            algorithm="differential_privacy",
            hash_sha256="a" * 64,
            certificate_identifier="test-cert-orphan",
            owner_user_id=user_id,
            status=CertificateStatus.COMPLETED,
        )
        session.add(certificate)
        await session.commit()

    response = await client.delete(f"/api/v1/users/{user_id}/permanent", headers=headers)
    assert response.status_code == 200
    assert response.json()["message"] == "User account permanently deleted."

    async with async_session_test() as session:
        # User is gone
        user_gone = await session.get(User, user_id)
        assert user_gone is None
        # Dataset still exists with nulled uploader
        ds = await session.get(Dataset, dataset.id)
        assert ds is not None
        assert ds.uploaded_by_user_id is None
        # Certificate still exists with nulled owner
        cert = await session.get(Certificate, certificate.id)
        assert cert is not None
        assert cert.owner_user_id is None


@pytest.mark.asyncio
async def test_get_current_user_deleted_raises_exception(test_user):
    from datetime import datetime

    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.deleted_at = datetime.now(UTC)
        user.status = UserStatus.DELETED
        await session.commit()

        token = create_access_token(subject=str(test_user.id), role=test_user.role)
        with pytest.raises(AuthenticationException) as exc:
            await get_current_user(token=token, session=session)

    assert exc.value.message == "Could not validate credentials"
    assert exc.value.code == "unauthorized"


@pytest.mark.asyncio
async def test_register_passwords_do_not_match(client: AsyncClient):
    response = await client.post(
        "/api/v1/users/register",
        json={
            "email": "mismatch@test.com",
            "first_name": "Test",
            "last_name": "User",
            "password": "Password@123",
            "password_confirmation": "Different@123",
            "security_question": "Question?",
            "security_answer": "Rex",
        },
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_register_password_missing_lowercase(client: AsyncClient):
    response = await client.post(
        "/api/v1/users/register",
        json={
            "email": "nolower@test.com",
            "first_name": "Test",
            "last_name": "User",
            "password": "PASSWORD@123",
            "password_confirmation": "PASSWORD@123",
            "security_question": "Question?",
            "security_answer": "Rex",
        },
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_register_password_missing_number(client: AsyncClient):
    response = await client.post(
        "/api/v1/users/register",
        json={
            "email": "nonumber@test.com",
            "first_name": "Test",
            "last_name": "User",
            "password": "Password@ABC",
            "password_confirmation": "Password@ABC",
            "security_question": "Question?",
            "security_answer": "Rex",
        },
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_hard_delete_own_account_forbidden(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.delete(f"/api/v1/users/{test_user.id}/permanent", headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_deactivate_user_returns_success_message(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        target = await create_user(session, "todeactivate@example.com", UserStatus.ACTIVE)

    headers = await get_auth_headers(client)
    response = await client.patch(f"/api/v1/users/{target.id}/deactivate", headers=headers)
    assert response.status_code == 200
    assert response.json()["message"] == "User account deactivated successfully."


@pytest.mark.asyncio
async def test_admin_register_returns_success_message(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.post(
        "/api/v1/users/admin/register",
        json={
            "email": "adminreturn@example.com",
            "first_name": "Admin",
            "last_name": "Return",
            "password": "Password@123",
            "password_confirmation": "Password@123",
            "security_question": "Question?",
            "security_answer": "Answer",
            "role": "ADMIN",
        },
        headers=headers,
    )
    assert response.status_code == 200
    assert response.json()["message"] == "Account created. Activation email sent."


@pytest.mark.asyncio
async def test_admin_cannot_deactivate_own_account(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.patch(f"/api/v1/users/{test_user.id}/deactivate", headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_deactivate_already_inactive_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        target = await create_user(session, "pending_target@example.com", UserStatus.PENDING)

    headers = await get_auth_headers(client)
    response = await client.patch(f"/api/v1/users/{target.id}/deactivate", headers=headers)
    assert response.status_code == 200
    assert response.json()["message"] == "User account is already inactive."


@pytest.mark.asyncio
async def test_deactivate_deleted_user_forbidden(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        target = await create_user(session, "deleted_target@example.com", UserStatus.DELETED)

    headers = await get_auth_headers(client)
    response = await client.patch(f"/api/v1/users/{target.id}/deactivate", headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_soft_delete_already_deleted_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        target = await create_user(session, "already_deleted@example.com", UserStatus.DELETED)

    headers = await get_auth_headers(client)
    response = await client.delete(f"/api/v1/users/{target.id}", headers=headers)
    assert response.status_code == 200
    assert response.json()["message"] == "User account is already deleted."


@pytest.mark.asyncio
async def test_admin_cannot_reactivate_own_account(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.patch(f"/api/v1/users/{test_user.id}/reactivate", headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_reactivate_deleted_user_forbidden(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        target = await create_user(session, "deleted_reactivate@example.com", UserStatus.DELETED)

    headers = await get_auth_headers(client)
    response = await client.patch(f"/api/v1/users/{target.id}/reactivate", headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_reactivate_non_disabled_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        target = await create_user(session, "active_reactivate@example.com", UserStatus.ACTIVE)

    headers = await get_auth_headers(client)
    response = await client.patch(f"/api/v1/users/{target.id}/reactivate", headers=headers)
    assert response.status_code == 200
    assert response.json()["message"] == "User account is not disabled."


@pytest.mark.asyncio
async def test_restore_non_deleted_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        target = await create_user(session, "active_restore@example.com", UserStatus.ACTIVE)

    headers = await get_auth_headers(client)
    response = await client.patch(f"/api/v1/users/{target.id}/restore", headers=headers)
    assert response.status_code == 200
    assert response.json()["message"] == "User account is not deleted."


@pytest.mark.asyncio
async def test_deactivate_nonexistent_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.patch("/api/v1/users/999999/deactivate", headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_soft_delete_nonexistent_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.delete("/api/v1/users/999999", headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_hard_delete_nonexistent_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.delete("/api/v1/users/999999/permanent", headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_restore_nonexistent_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.patch("/api/v1/users/999999/restore", headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_reactivate_nonexistent_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.patch("/api/v1/users/999999/reactivate", headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_get_current_user_success(test_user):
    async with async_session_test() as session:
        token = create_access_token(subject=str(test_user.id), role=test_user.role)
        result = await get_current_user(token=token, session=session)

    assert result.id == test_user.id
    assert result.email == test_user.email
    assert result.status == UserStatus.ACTIVE


@pytest.mark.asyncio
async def test_list_users_with_excluded_param(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.get("/api/v1/users/?limit=10&offset=0", headers=headers)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_list_users_with_single_filter(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.get("/api/v1/users/?status=ACTIVE", headers=headers)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_list_users_with_triple_filter_appends_to_list(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.get("/api/v1/users/?status=ACTIVE&status=PENDING&status=DISABLED", headers=headers)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_admin_can_reactivate_disabled_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        target = await create_user(session, "disabled_target@example.com", UserStatus.DISABLED)

    headers = await get_auth_headers(client)
    response = await client.patch(f"/api/v1/users/{target.id}/reactivate", headers=headers)
    assert response.status_code == 200
    assert response.json()["message"] == "User account reactivated. Activation email sent."


@pytest.mark.asyncio
async def test_client_cannot_reactivate_user(client: AsyncClient, test_user):
    headers = await get_auth_headers(client)
    response = await client.patch(f"/api/v1/users/{test_user.id}/reactivate", headers=headers)
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_user_cannot_update_another_user(client: AsyncClient, test_user):
    async with async_session_test() as session:
        target = await create_user(session, "other@test.com", UserStatus.ACTIVE)

    headers = await get_auth_headers(client)
    response = await client.put(f"/api/v1/users/{target.id}", json={"first_name": "Hacked"}, headers=headers)
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_update_nonexistent_user(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.put("/api/v1/users/999999", json={"first_name": "Updated"}, headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_activate_account_nonexistent_email(client: AsyncClient):
    token = create_verification_token("ghost@test.com")
    response = await client.post("/api/v1/users/activate", json={"token": token})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_activate_already_active_account(client: AsyncClient, test_user):
    token = create_verification_token(test_user.email)
    response = await client.post("/api/v1/users/activate", json={"token": token})
    assert response.status_code == 200
    assert response.json()["message"] == "Account already activated."


@pytest.mark.asyncio
async def test_activate_disabled_account(client: AsyncClient):
    async with async_session_test() as session:
        await create_user(session, "disabled@test.com", UserStatus.DISABLED)

    token = create_verification_token("disabled@test.com")
    response = await client.post("/api/v1/users/activate", json={"token": token})
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_resend_activation_deleted_user(client: AsyncClient, mock_redis):
    async with async_session_test() as session:
        await create_user(session, "deleted_resend@test.com", UserStatus.DELETED)

    response = await client.post("/api/v1/users/resend-activation", json={"email": "deleted_resend@test.com"})
    assert response.status_code == 200
    assert response.json()["message"] == (
        "If the account exists and is not active, a new activation email has been sent, you can try again in 1 minute."
    )


@pytest.mark.asyncio
async def test_admin_get_nonexistent_user_by_id(client: AsyncClient, test_user):
    await promote_to_admin(test_user.id)
    headers = await get_auth_headers(client)
    response = await client.get("/api/v1/users/999999", headers=headers)
    assert response.status_code == 404


@pytest.mark.asyncio
async def test_resend_activation_pending_user(client: AsyncClient, mock_redis):
    async with async_session_test() as session:
        await create_user(session, "pending_resend@test.com", UserStatus.PENDING)

    response = await client.post("/api/v1/users/resend-activation", json={"email": "pending_resend@test.com"})
    assert response.status_code == 200
    assert response.json()["message"] == (
        "If the account exists and is not active, a new activation email has been sent, you can try again in 1 minute."
    )


@pytest.mark.asyncio
async def test_user_cannot_update_role_or_status(client: AsyncClient, test_user):
    """Covers: extra='forbid' in UserUpdate rejects role/status fields with 422"""
    headers = await get_auth_headers(client)
    response = await client.put(
        f"/api/v1/users/{test_user.id}",
        json={"first_name": "Hacker", "role": "ADMIN", "status": "ACTIVE"},
        headers=headers,
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_error"


@pytest.mark.asyncio
async def test_client_cannot_register_admin(client: AsyncClient, test_user):
    """Covers: /admin/register is admin-only, client receives 401"""
    headers = await get_auth_headers(client)
    response = await client.post(
        "/api/v1/users/admin/register",
        json={
            "email": "sneakyadmin@test.com",
            "first_name": "Sneaky",
            "last_name": "User",
            "password": "Password@123",
            "password_confirmation": "Password@123",
            "security_question": "Q",
            "security_answer": "A",
        },
        headers=headers,
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_unauthenticated_cannot_register_admin(client: AsyncClient):
    """Covers: /admin/register without token returns 401"""
    response = await client.post(
        "/api/v1/users/admin/register",
        json={
            "email": "notoken@test.com",
            "first_name": "No",
            "last_name": "Token",
            "password": "Password@123",
            "password_confirmation": "Password@123",
            "security_question": "Q",
            "security_answer": "A",
        },
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_register_with_sql_injection_in_name(client: AsyncClient):
    """Covers: SQL injection attempt in first_name is rejected with 422 (min_length fails)"""
    response = await client.post(
        "/api/v1/users/register",
        json={
            "email": "injection@test.com",
            "first_name": "a",
            "last_name": "'; DROP TABLE users; --",
            "password": "Password@123",
            "password_confirmation": "Password@123",
            "security_question": "Q",
            "security_answer": "A",
        },
    )
    assert response.status_code == 422


@pytest.mark.asyncio
async def test_register_with_extremely_long_fields(client: AsyncClient):
    """Covers: first_name exceeding max_length=50 is rejected with 422"""
    response = await client.post(
        "/api/v1/users/register",
        json={
            "email": "longfield@test.com",
            "first_name": "A" * 51,
            "last_name": "User",
            "password": "Password@123",
            "password_confirmation": "Password@123",
            "security_question": "Q",
            "security_answer": "A",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_error"


@pytest.mark.asyncio
async def test_admin_list_users_default_returns_only_active(client: AsyncClient, test_user):
    """Covers: list without status filter returns only ACTIVE users by default"""
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        await create_user(session, "pending_default@test.com", UserStatus.PENDING)
        await create_user(session, "deleted_default@test.com", UserStatus.DELETED)
        await create_user(session, "disabled_default@test.com", UserStatus.DISABLED)

    headers = await get_auth_headers(client)
    response = await client.get("/api/v1/users/", headers=headers)

    assert response.status_code == 200
    statuses = [u["status"] for u in response.json()["items"]]
    assert all(s == "ACTIVE" for s in statuses)


@pytest.mark.asyncio
async def test_admin_list_users_filter_by_deleted(client: AsyncClient, test_user):
    """Covers: status__eq=DELETED overrides default ACTIVE filter"""
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        await create_user(session, "deleted_filter@test.com", UserStatus.DELETED)

    headers = await get_auth_headers(client)
    response = await client.get("/api/v1/users/?status__eq=DELETED", headers=headers)

    assert response.status_code == 200
    statuses = [u["status"] for u in response.json()["items"]]
    assert all(s == "DELETED" for s in statuses)


@pytest.mark.asyncio
async def test_admin_list_users_filter_by_pending(client: AsyncClient, test_user):
    """Covers: status__eq=PENDING overrides default ACTIVE filter"""
    await promote_to_admin(test_user.id)
    async with async_session_test() as session:
        await create_user(session, "pending_filter@test.com", UserStatus.PENDING)

    headers = await get_auth_headers(client)
    response = await client.get("/api/v1/users/?status__eq=PENDING", headers=headers)

    assert response.status_code == 200
    statuses = [u["status"] for u in response.json()["items"]]
    assert all(s == "PENDING" for s in statuses)


@pytest.mark.asyncio
async def test_change_password_success(client: AsyncClient, mock_redis):
    """Covers: successfully changing password and logging in with the new one"""
    async with async_session_test() as session:
        await create_user(session, "changepw@test.com", UserStatus.ACTIVE)

    login_res = await client.post("/api/v1/auth/login", json={"email": "changepw@test.com", "password": "password123"})
    tokens = login_res.json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    response = await client.post(
        "/api/v1/users/change-password",
        json={
            "old_password": "password123",
            "new_password": "NewStrongPassword@123",
            "new_password_confirmation": "NewStrongPassword@123",
        },
        headers=headers,
    )

    assert response.status_code == 200

    login_new_res = await client.post(
        "/api/v1/auth/login", json={"email": "changepw@test.com", "password": "NewStrongPassword@123"}
    )
    assert login_new_res.status_code == 200


@pytest.mark.asyncio
async def test_change_password_incorrect_old_password(client: AsyncClient, mock_redis):
    """Covers: submitting incorrect old password returns 403 Forbidden"""
    async with async_session_test() as session:
        await create_user(session, "wrongoldpw@test.com", UserStatus.ACTIVE)

    login_res = await client.post(
        "/api/v1/auth/login", json={"email": "wrongoldpw@test.com", "password": "password123"}
    )
    tokens = login_res.json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    response = await client.post(
        "/api/v1/users/change-password",
        json={
            "old_password": "wrong_password",
            "new_password": "NewStrongPassword@123",
            "new_password_confirmation": "NewStrongPassword@123",
        },
        headers=headers,
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_change_password_validation_errors(client: AsyncClient, test_user):
    """Covers: schema validations (weak password, mismatched confirmation)"""
    headers = await get_auth_headers(client)

    res_mismatch = await client.post(
        "/api/v1/users/change-password",
        json={
            "old_password": "password123",
            "new_password": "NewPassword@123",
            "new_password_confirmation": "Different@123",
        },
        headers=headers,
    )
    assert res_mismatch.status_code == 422

    res_weak = await client.post(
        "/api/v1/users/change-password",
        json={"old_password": "password123", "new_password": "weak", "new_password_confirmation": "weak"},
        headers=headers,
    )
    assert res_weak.status_code == 422


@pytest.mark.asyncio
async def test_forgot_password_existing_user(client: AsyncClient, mock_redis):
    """Covers: Requesting a reset link for an active user returns a generic success message."""
    async with async_session_test() as session:
        await create_user(session, "forgot@test.com", UserStatus.ACTIVE)

    response = await client.post("/api/v1/users/forgot-password", json={"email": "forgot@test.com"})
    assert response.status_code == 200
    assert "password reset link" in response.json()["message"]


@pytest.mark.asyncio
async def test_forgot_password_nonexistent_user_prevents_enumeration(client: AsyncClient, mock_redis):
    """Covers: Requesting a reset link for a ghost email returns the EXACT same message (Security)."""
    response = await client.post("/api/v1/users/forgot-password", json={"email": "ghost@test.com"})
    assert response.status_code == 200
    assert "password reset link" in response.json()["message"]


@pytest.mark.asyncio
async def test_reset_password_success_invalidates_session(client: AsyncClient, mock_redis):
    """Covers: Successfully resetting password logs the user out of all old sessions."""
    from app.core.security import create_password_reset_token

    async with async_session_test() as session:
        await create_user(session, "reset@test.com", UserStatus.ACTIVE)

    login_res = await client.post("/api/v1/auth/login", json={"email": "reset@test.com", "password": "password123"})
    old_token = login_res.json()["access_token"]
    await asyncio.sleep(1)
    reset_token = create_password_reset_token("reset@test.com")

    response = await client.post(
        "/api/v1/users/reset-password",
        json={"token": reset_token, "new_password": "NewPassword@123", "new_password_confirmation": "NewPassword@123"},
    )
    assert response.status_code == 200

    me_res = await client.get("/api/v1/users/me", headers={"Authorization": f"Bearer {old_token}"})
    assert me_res.status_code == 401


@pytest.mark.asyncio
async def test_reset_password_invalid_token(client: AsyncClient):
    """Covers: Submitting a mangled or expired token returns 401 Unauthorized."""
    response = await client.post(
        "/api/v1/users/reset-password",
        json={
            "token": "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.invalid.payload",
            "new_password": "NewPassword@123",
            "new_password_confirmation": "NewPassword@123",
        },
    )
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_forgot_password_cooldown_prevents_spam(client: AsyncClient, mock_redis):
    """Covers: Repeated forgot-password requests within cooldown are silently ignored to prevent email spam."""
    async with async_session_test() as session:
        await create_user(session, "cooldown_forgot@test.com", UserStatus.ACTIVE)

    with patch("app.services.email.EmailService.send_password_reset_email") as mock_send_email:
        res1 = await client.post("/api/v1/users/forgot-password", json={"email": "cooldown_forgot@test.com"})
        assert res1.status_code == 200

        res2 = await client.post("/api/v1/users/forgot-password", json={"email": "cooldown_forgot@test.com"})
        assert res2.status_code == 200

        res3 = await client.post("/api/v1/users/forgot-password", json={"email": "cooldown_forgot@test.com"})
        assert res3.status_code == 200

        mock_send_email.assert_called_once()


@pytest.mark.asyncio
async def test_resend_activation_cooldown_prevents_spam(client: AsyncClient, mock_redis):
    """Covers: Repeated resend-activation requests within cooldown are silently ignored to prevent email spam."""
    async with async_session_test() as session:
        await create_user(session, "cooldown_resend@test.com", UserStatus.PENDING)

    with patch("app.services.email.EmailService.send_activation_email") as mock_send_email:
        res1 = await client.post("/api/v1/users/resend-activation", json={"email": "cooldown_resend@test.com"})
        assert res1.status_code == 200

        res2 = await client.post("/api/v1/users/resend-activation", json={"email": "cooldown_resend@test.com"})
        assert res2.status_code == 200

        mock_send_email.assert_called_once()
