import pytest
from httpx import AsyncClient
from .conftest import async_session_test
from app.core.security import get_password_hash, create_verification_token, create_access_token
from app.models.user import UserRole, User
from app.api.v1.dependencies.auth import get_current_user
from app.core.exceptions import AuthenticationException
from app.repositories.user import UserRepository



@pytest.mark.asyncio
async def test_get_me_protected(client: AsyncClient, test_user):
    # Login
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )

    assert login_res.status_code == 200, f"Login failed: {login_res.text}"
    data = login_res.json()
    assert "access_token" in data

    token = data["access_token"]
    
    # Request using the real ID of test_user
    headers = {"Authorization": f"Bearer {token}"}
    response = await client.get("/api/v1/users/me", headers=headers)
    
    assert response.status_code == 200
    data = response.json()
    assert data["email"] == "test@example.com"

@pytest.mark.asyncio
async def test_get_me_unauthorized(client: AsyncClient, test_user):
    # Trying to access the route with a real ID, but without Authorization header
    response = await client.get("/api/v1/users/me")
    
    # FastAPI should block before processing the route because the dependency
    # CurrentUser (which uses OAuth2PasswordBearer) will throw an exception.
    assert response.status_code == 401
    data = response.json()
    
    # As the error comes from FastAPI (OAuth2), it will be handled by StarletteHTTPException
    assert data["error"]["code"] == "http_error"
    assert data["error"]["message"] == "Not authenticated"

@pytest.mark.asyncio
async def test_non_admin_cannot_get_user_by_id(client: AsyncClient, test_user):
    # Create a second user in the database
    async with async_session_test() as session:
        other_user = User(
            email="other@example.com",
            first_name="Other",
            middle_name="User",
            last_name="Test",
            hashed_password=get_password_hash("password123"),
            security_question="Question",
            hashed_security_answer=get_password_hash("Answer"),
            is_active=True,
            role=UserRole.CLIENT,
        )
        session.add(other_user)
        await session.commit()
        await session.refresh(other_user)

    # Login with first user (test_user)
    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Try to access the second user's profile (other_user.id)
    response = await client.get(f"/api/v1/users/{other_user.id}", headers=headers)

    # Should return 401
    assert response.status_code == 401
    data = response.json()
    assert data["error"]["code"] == "unauthorized"

@pytest.mark.asyncio
async def test_admin_can_get_user_by_id(client: AsyncClient, test_user):

    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.role = UserRole.ADMIN
        await session.commit()

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )

    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.get(f"/api/v1/users/{test_user.id}", headers=headers)

    assert response.status_code == 200

@pytest.mark.asyncio
async def test_user_can_update_own_profile(client: AsyncClient, test_user):

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )

    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    payload = {
        "first_name": "Updated",
        "last_name": "Name"
    }

    response = await client.put(
        f"/api/v1/users/{test_user.id}",
        json=payload,
        headers=headers
    )

    assert response.status_code == 200
    data = response.json()

    assert data["first_name"] == "Updated"

@pytest.mark.asyncio
async def test_admin_can_list_users(client: AsyncClient, test_user):

    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.role = UserRole.ADMIN
        await session.commit()

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )

    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.get("/api/v1/users/", headers=headers)

    assert response.status_code == 200

@pytest.mark.asyncio
async def test_client_cannot_list_users(client: AsyncClient, test_user):

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )

    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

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
        "security_answer": "Answer"
    }

    response = await client.post(
        "/api/v1/users/register",
        json=payload
    )

    assert response.status_code == 200

@pytest.mark.asyncio
async def test_activate_account(client: AsyncClient):
    email = "inactive@test.com"
    
    async with async_session_test() as session:
        user = User(
            email=email,
            first_name="Inactive",
            last_name="User",
            hashed_password=get_password_hash("password123"),
            security_question="Question",
            hashed_security_answer=get_password_hash("answer"),
            is_active=False,
            role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()

    token = create_verification_token(email)
    response = await client.post("/api/v1/users/activate", json={"token": token})

    assert response.status_code == 200

async def test_activate_account_invalid_token(client: AsyncClient):
    token = create_verification_token("ghost@test.com") 

    response = await client.post("/api/v1/users/activate", json={"token": token})

    assert response.status_code == 401

@pytest.mark.asyncio
async def test_resend_activation(client: AsyncClient, test_user):

    payload = {
        "email": test_user.email
    }

    response = await client.post(
        "/api/v1/users/resend-activation",
        json=payload
    )

    assert response.status_code == 200

@pytest.mark.asyncio
async def test_admin_can_promote_user(client: AsyncClient, test_user):

    async with async_session_test() as session:
        admin = await session.get(User, test_user.id)
        admin.role = UserRole.ADMIN
        await session.commit()

        new_user = User(
            email="client@test.com",
            first_name="Client",
            middle_name="User",
            last_name="Test",
            hashed_password=get_password_hash("password123"),
            security_question="Question",
            hashed_security_answer=get_password_hash("Answer"),
            is_active=True,
            role=UserRole.CLIENT,
        )

        session.add(new_user)
        await session.commit()
        await session.refresh(new_user)

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )

    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.patch(
        f"/api/v1/users/{new_user.id}/promote-admin",
        headers=headers
    )

    assert response.status_code == 200

@pytest.mark.asyncio
async def test_admin_can_demote_user(client: AsyncClient, test_user):

    async with async_session_test() as session:
        admin = await session.get(User, test_user.id)
        admin.role = UserRole.ADMIN
        await session.commit()

        new_user = User(
            email="client@test.com",
            first_name="Client",
            middle_name="User",
            last_name="Test",
            hashed_password=get_password_hash("password123"),
            security_question="Question",
            hashed_security_answer=get_password_hash("Answer"),
            is_active=True,
            role=UserRole.CLIENT,
        )

        session.add(new_user)
        await session.commit()
        await session.refresh(new_user)

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )

    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.patch(
        f"/api/v1/users/{new_user.id}/demote-admin",
        headers=headers
    )

    assert response.status_code == 200

# These 3 next tests call get_current_user from api/v1/dependencies/auth directly (bypassing HTTP routing) to ensure
# coverage tools can track each branch of the function. Testing via HTTP routes
# executes the dependency correctly at runtime, but pytest-cov may fail when the function is resolved
# through FastAPI's dependency injection system.

@pytest.mark.asyncio
async def test_get_current_user_not_found_raises_exception():
    async with async_session_test() as session:
        repo = UserRepository(session)
        token = create_access_token(subject="9999", role=UserRole.CLIENT)

        with pytest.raises(AuthenticationException) as exc:
            await get_current_user(token=token, user_repository=repo)
    
    assert exc.value.message == "Could not validate credentials"
    assert exc.value.code == "unauthorized"


@pytest.mark.asyncio
async def test_get_current_user_inactive_raises_exception(test_user):
    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.is_active = False
        await session.commit()

        repo = UserRepository(session)
        token = create_access_token(subject=str(test_user.id), role=test_user.role)

        with pytest.raises(AuthenticationException) as exc:
            await get_current_user(token=token, user_repository=repo)

    assert exc.value.message == "Could not validate credentials"
    assert exc.value.code == "unauthorized"


@pytest.mark.asyncio
async def test_get_current_user_success(test_user):
    async with async_session_test() as session:
        repo = UserRepository(session)
        token = create_access_token(subject=str(test_user.id), role=test_user.role)

        result = await get_current_user(token=token, user_repository=repo)

    assert result.id == test_user.id
    assert result.email == test_user.email
    assert result.is_active is True

#these next 4 tests cover queryparams filters

@pytest.mark.asyncio
async def test_list_users_with_excluded_param(client: AsyncClient, test_user):

    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.role = UserRole.ADMIN
        await session.commit()

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.get(
        "/api/v1/users/?limit=10&offset=0",
        headers=headers
    )
    assert response.status_code == 200

@pytest.mark.asyncio
async def test_list_users_with_single_filter(client: AsyncClient, test_user):

    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.role = UserRole.ADMIN
        await session.commit()

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.get(
        "/api/v1/users/?is_active=true",
        headers=headers
    )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_list_users_with_duplicate_filter_becomes_list(client: AsyncClient, test_user):

    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.role = UserRole.ADMIN
        await session.commit()

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.get(
        "/api/v1/users/?role=admin&role=client",
        headers=headers
    )
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_list_users_with_triple_filter_appends_to_list(client: AsyncClient, test_user):

    async with async_session_test() as session:
        user = await session.get(User, test_user.id)
        user.role = UserRole.ADMIN
        await session.commit()

    login_res = await client.post(
        "/api/v1/auth/login",
        json={"email": "test@example.com", "password": "password123"}
    )
    token = login_res.json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    response = await client.get(
        "/api/v1/users/?role=admin&role=client&role=superuser",
        headers=headers
    )
    assert response.status_code == 200