import pytest
from httpx import AsyncClient


@pytest.mark.asyncio
async def test_register_user_password_mismatch(client: AsyncClient):
    response = await client.post(
        "/api/v1/users/register",
        json={
            "email": "newuser@example.com",
            "first_name": "New",
            "middle_name": "User",
            "last_name": "Test",
            "password": "password123",
            "password_confirmation": "different_password",
            "security_question": "Question",
            "security_answer": "Answer",
        },
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_error"


@pytest.mark.asyncio
async def test_register_password_missing_uppercase(client: AsyncClient):
    """Covers: password without uppercase letter , 422"""
    response = await client.post(
        "/api/v1/users/register",
        json={
            "email": "noupper@test.com",
            "first_name": "Test",
            "last_name": "User",
            "password": "password@123",
            "password_confirmation": "password@123",
            "security_question": "Question",
            "security_answer": "Answer",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_error"


@pytest.mark.asyncio
async def test_register_password_missing_special_char(client: AsyncClient):
    """Covers: password without special character , 422"""
    response = await client.post(
        "/api/v1/users/register",
        json={
            "email": "nospecial@test.com",
            "first_name": "Test",
            "last_name": "User",
            "password": "Password123",
            "password_confirmation": "Password123",
            "security_question": "Question",
            "security_answer": "Answer",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_error"


@pytest.mark.asyncio
async def test_register_invalid_email_format(client: AsyncClient):
    """Covers: malformed email rejected by Pydantic EmailStr , 422"""
    response = await client.post(
        "/api/v1/users/register",
        json={
            "email": "not-an-email",
            "first_name": "Test",
            "last_name": "User",
            "password": "Password@123",
            "password_confirmation": "Password@123",
            "security_question": "Question",
            "security_answer": "Answer",
        },
    )
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_error"
