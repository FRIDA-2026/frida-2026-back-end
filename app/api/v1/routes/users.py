from fastapi import APIRouter, BackgroundTasks

from app.schemas.user.response import UserGetResponse, AdminUserResponse
from app.schemas.user.request import UserCreate, UserUpdate, ChangePasswordRequest
from app.schemas.pagination import PaginatedResponse
from app.api.v1.dependencies.services import UserServiceDep
from app.api.v1.dependencies.auth import CurrentUser
from app.api.v1.dependencies.query_params import QueryParamsDep
from app.api.v1.dependencies.permissions import AdminRequired
from app.schemas.email import ActivateAccountRequest,ResendActivationRequest
from app.schemas.common import GenericMessage
from app.schemas.user.request import PasswordResetRequest, PasswordResetConfirm
from app.schemas.auth.response import TokenResponse
from app.api.v1.dependencies.auth import TokenDep
from app.schemas.auth.request import RefreshTokenRequest

router = APIRouter()

@router.get("/me", response_model=UserGetResponse, summary="Get current user profile")
async def get_current_user_profile(
    current_user: CurrentUser,
):
    """
    Retrieve the authenticated user's profile.
    """
    return current_user

@router.post("/activate", response_model=GenericMessage, summary="Activate account via API (JSON)")
async def activate_account_api(
    payload: ActivateAccountRequest,
    user_service: UserServiceDep
):
    return await user_service.activate_account(payload.token)

@router.get("/{user_id}", response_model=AdminUserResponse, summary="Get user profile by ID (Admin only)")
async def get_user_profile(
    user_id: int,
    user_service: UserServiceDep,
    admin_user: AdminRequired,
    
):
    """
    Retrieve a user's profile by their id. Only admins can perform this action.
    """
    return await user_service.get_user_profile_by_id(user_id)



@router.get("/", response_model=PaginatedResponse[AdminUserResponse], summary="list users with filters and pagination")
async def list_users(
    user_service: UserServiceDep,
    query: QueryParamsDep,
    admin_user: AdminRequired
):  
    """
    List all users. Only admins can perform this action.
    """
    return await user_service.list_users(query)


@router.put("/{user_id}", response_model=UserGetResponse, summary="Update user profile")
async def update_user_profile(
    user_id: int,
    user_data: UserUpdate,
    current_user: CurrentUser,
    user_service: UserServiceDep
):
    """
    Update a user's profile.
    """
    return await user_service.update_user(user_id, user_data, current_user)

@router.post("/change-password", response_model=TokenResponse, summary="Change user password")
async def change_password(
    payload: ChangePasswordRequest,
    current_user: CurrentUser,
    user_service: UserServiceDep,
):
    """
    Change the authenticated user's password.
    Invalidates all existing sessions and returns a fresh token pair.
    """
    return await user_service.change_password(
        current_user.id,
        payload,
    )
 
@router.post("/forgot-password", response_model=GenericMessage, summary="Request password reset email")
async def forgot_password(
    payload: PasswordResetRequest,
    background_tasks: BackgroundTasks,
    user_service: UserServiceDep,
):
    """
    Send a password reset link to the provided email address.
    Always returns a generic response to prevent user enumeration.
    """
    return await user_service.request_password_reset(payload.email, background_tasks)
 
 
@router.post("/reset-password", response_model=GenericMessage, summary="Reset password using token")
async def reset_password(
    payload: PasswordResetConfirm,
    user_service: UserServiceDep,
):
    """
    Reset the user's password using a valid reset token received by email.
    The new password must be confirmed by providing it twice.
    All existing sessions are invalidated upon success.
    """
    return await user_service.reset_password(payload)

@router.post("/register", response_model=GenericMessage, summary="User Registration")
async def register_user(
    user_in: UserCreate,
    background_tasks: BackgroundTasks,
    user_service: UserServiceDep
):
    """
    create an user and send email activation.
    """
    return await user_service.create_user(user_in, background_tasks)

@router.post("/resend-activation", response_model=GenericMessage, summary="resend activate email")
async def resend_activation(
    payload: ResendActivationRequest,
    background_tasks: BackgroundTasks,
    user_service: UserServiceDep
):
    """
    resend email activate account.
    """
    return await user_service.resend_activation(payload.email, background_tasks)

@router.patch("/{user_id}/deactivate", response_model=GenericMessage, summary="Deactivate user account (Admin Only)")
async def deactivate_user(
    user_id: int,
    user_service: UserServiceDep,
    admin_user: AdminRequired
):
    """
    Deactivate a user account. Only admins can perform this action.
    """
    return await user_service.deactivate_user(user_id, admin_user.id)

@router.post("/admin/register", response_model=GenericMessage, summary="User Admin Registration (Admin Only)")
async def register_user_admin(
    user_in: UserCreate,
    background_tasks: BackgroundTasks,
    user_service: UserServiceDep,
    admin_user: AdminRequired
):
    """
    create an user and send email activation.
    """
    return await user_service.create_admin(user_in, background_tasks)

@router.delete("/{user_id}", response_model=GenericMessage, summary="Soft delete user account (Admin Only)")
async def soft_delete_user(
    user_id: int,
    user_service: UserServiceDep,
    admin_user: AdminRequired
):
    """
    Soft delete a user account. Only admins can perform this action.
    """
    return await user_service.soft_delete_user(user_id, admin_user.id)

@router.delete("/{user_id}/permanent", response_model=GenericMessage, summary="Permanently delete user account (Admin Only)")
async def hard_delete_user(
    user_id: int,
    user_service: UserServiceDep,
    admin_user: AdminRequired
):
    """
    Permanently delete a user account, requires account to be soft deleted first. Only admins can perform this action.
    """
    return await user_service.hard_delete_user(user_id, admin_user.id)

@router.patch("/{user_id}/restore", response_model=GenericMessage, summary="Restore soft deleted user account (Admin Only)")
async def restore_user(
    user_id: int,
    background_tasks: BackgroundTasks,
    user_service: UserServiceDep,
    admin_user: AdminRequired
):
    """
    Restore a soft deleted user account, account will require email reactivation. Only admins can perform this action.
    """
    return await user_service.restore_user(user_id, admin_user.id, background_tasks)

@router.patch("/{user_id}/reactivate", response_model=GenericMessage, summary="Reactivate disabled user account (Admin Only)")
async def reactivate_user(
    user_id: int,
    background_tasks: BackgroundTasks,
    user_service: UserServiceDep,
    admin_user: AdminRequired
):
    """
    Reactivate a disabled user account. Account will require email reactivation. Only admins can perform this action.
    """
    return await user_service.reactivate_user(user_id, admin_user.id, background_tasks)