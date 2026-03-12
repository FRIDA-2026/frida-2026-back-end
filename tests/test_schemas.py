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
            "security_answer": "Answer"
        }
    )

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "request_validation_error"