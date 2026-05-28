from fastapi import APIRouter
from fastapi.security import OAuth2PasswordRequestForm
from fastapi import Depends

from app.schemas.auth.response import TokenResponse
from app.schemas.auth.request import LoginRequest, RefreshTokenRequest
from app.api.v1.dependencies.services import AuthServiceDep
from app.api.v1.dependencies.auth import TokenDep
from app.schemas.common import GenericMessage

router = APIRouter()

@router.post("/login", response_model=TokenResponse, summary="Authenticate user and return tokens")
async def login(auth_data: LoginRequest, auth_service: AuthServiceDep):
    """
    Login for all users (ADMIN/CLIENT).
    Returns an access token and a refresh token.
    """
    return await auth_service.authenticate_user(
        email=auth_data.email,
        password=auth_data.password,
    )


@router.post("/login/access-token", response_model=TokenResponse, include_in_schema=False)
async def login_swagger(
    auth_service: AuthServiceDep,
    form_data: OAuth2PasswordRequestForm = Depends()
):
    """
    Exclusive route for Swagger's 'Authorize' button.
    Uses form-data instead of JSON.
    """
    return await auth_service.authenticate_user(
        email=form_data.username,
        password=form_data.password,
    )


@router.post("/refresh-token", response_model=TokenResponse, summary="Refresh access token using refresh token")
async def refresh_token(
    auth_service: AuthServiceDep,
    refresh_data: RefreshTokenRequest
):
    """
    Refresh the access token using a valid refresh token.
    """
    return await auth_service.refresh_access_token(refresh_token=refresh_data.refresh_token)


@router.post("/logout", response_model=GenericMessage, summary="Logout user and revoke tokens")
async def logout(
    auth_service: AuthServiceDep,
    access_token: TokenDep,
    refresh_data: RefreshTokenRequest
):
    """
    Logout the user by revoking the access and refresh tokens.
    """
    return await auth_service.logout(
        access_token=access_token,
        refresh_token=refresh_data.refresh_token
    )