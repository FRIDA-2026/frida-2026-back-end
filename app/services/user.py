from app.repositories.user import UserRepository
from app.api.v1.dependencies.query_params import QueryOptions
from app.schemas.pagination import PaginatedResponse
from app.schemas.common import GenericMessage
from app.core.exceptions import (
    EntityNotFoundException,
    PermissionDeniedException,
    InvalidActivationToken,
    ConflictException,
    AuthenticationException
)
from app.schemas.user.request import UserUpdate, UserCreate, ChangePasswordRequest
from app.models.user import User, UserRole, UserStatus
from fastapi import BackgroundTasks
from sqlalchemy.exc import IntegrityError
from app.core.security import (
    get_password_hash,
    verify_password,
    create_verification_token,
    verify_activation_token_email,
    create_password_reset_token,
    invalidate_user_tokens,
    create_access_token,
    create_refresh_token,
   )
from app.services.email import EmailService
import logging
from app.core.exceptions import InvalidPasswordResetToken
from app.schemas.user.request import PasswordResetConfirm
from app.schemas.auth.response import TokenResponse
from app.core.config import settings
from app.core.redis import redis_client
from app.core.security import verify_token
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

class UserService:
    def __init__(self, repository: UserRepository):
        self.repository = repository

    async def get_user_profile_by_id(self, user_id: int):
        """
        Get user profile by ID (admin only).
        """

        user = await self.repository.get_by_id(user_id)
        if not user:
            raise EntityNotFoundException("User")
        
        return user
    
    
    async def list_users(self, options: QueryOptions):
        """
        List users with pagination and optional filters.
        """
        total, users = await self.repository.list(options)

        return PaginatedResponse(
            total=total,
            limit=options.limit,
            offset=options.offset,
            items=users
        )
    
    
    async def update_user(self, user_id: int, user_data: UserUpdate, current_user: User):
        """
        Update user profile information.
        """
        if current_user.role != UserRole.ADMIN and current_user.id != user_id:
            raise PermissionDeniedException(
                "You can only update your own profile."
            )

        user = await self.repository.get_by_id(user_id)
        if not user:
            raise EntityNotFoundException("User")
        
        updated_data = user_data.model_dump(exclude_unset=True)
        updated_user = await self.repository.update(user, updated_data)

        await self.repository.db.commit()
        await self.repository.db.refresh(updated_user)

        return updated_user
    
    async def change_password(
        self,
        user_id: int,
        passwords_data: ChangePasswordRequest,
    ) -> TokenResponse:
        """
        Change the authenticated user's password.
 
        Invalidates ALL existing sessions for this user, then issues a
        fresh token pair so the client stays logged in without re-login.
        """
        user = await self.repository.get_by_id(user_id)
        if not user:
            raise EntityNotFoundException("User")
 
        if not verify_password(passwords_data.old_password, user.hashed_password):
            raise PermissionDeniedException("Incorrect old password.")
 
        user.hashed_password = get_password_hash(passwords_data.new_password)
        await self.repository.db.commit()
 
        if not await invalidate_user_tokens(user_id):
            logger.warning(
                "change_password: password changed but old sessions could not be "
                "invalidated for user %s", user_id
            )

        new_access_token = create_access_token(subject=str(user.id), role=user.role)
        new_refresh_token = create_refresh_token(subject=str(user.id))
 
        return TokenResponse(
            access_token=new_access_token,
            refresh_token=new_refresh_token,
            token_type="bearer",
            access_token_expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            refresh_token_expires_in=settings.REFRESH_TOKEN_EXPIRE_MINUTES * 60,
            role=user.role,
        )
 
    async def request_password_reset(
        self, email: str, background_tasks: BackgroundTasks
    ) -> GenericMessage:
        """
        Initiate a password reset flow for the given email address.
        """
        email = email.strip().lower()
        success_message = "If an account with that email exists and is active, a password reset link has been sent, you can try again in 1 minute."
        
        if await redis_client.is_rate_limited("pwd_reset", email):
            return GenericMessage(message=success_message)

        user = await self.repository.get_by_email(email)
 
        if user and user.status == UserStatus.ACTIVE:
            token = create_password_reset_token(user.email)
            background_tasks.add_task(
                EmailService.send_password_reset_email,
                user.email,
                token,
                user.first_name,
                user.last_name,
            )
 
        return GenericMessage(message=success_message)
 
    async def reset_password(self, payload: PasswordResetConfirm) -> GenericMessage:
        """
        Validate the reset token and update the user's password.

        Commit password change FIRST, then blacklist token best-effort.
        This avoids the TOCTOU where a token is consumed (SET NX) but the DB
        commit fails, leaving the user with a consumed token and unchanged password.
        """

        try:
            token_payload = verify_token(
                payload.token,
                settings.EMAIL_TOKEN_SECRET_KEY,
                "password_reset"
            )
        except AuthenticationException as exc:
            logger.warning(f"Password reset token verification failed: {exc}")
            raise InvalidPasswordResetToken("Invalid or expired password reset token.")

        email = token_payload.sub.strip().lower()

        new_hashed_password = get_password_hash(payload.new_password)

        if not token_payload.jti or not token_payload.exp:
            raise InvalidPasswordResetToken("Invalid or expired password reset token.")

        now = int(datetime.now(timezone.utc).timestamp())
        ttl = token_payload.exp - now

        if ttl <= 0:
            raise InvalidPasswordResetToken("Invalid or expired password reset token.")

        # ponytail: commit password FIRST, then consume token via SET NX.
        # If commit fails the token stays usable for retry (no TOCTOU).
        # If SET NX returns None the token was already consumed → reject replay.
        # If Redis is down, password changed anyway — the one-hour token window
        # is the only replay risk, acceptable degradation.
        user = await self.repository.get_by_email(email)
        if not user or user.status != UserStatus.ACTIVE:
            raise InvalidPasswordResetToken("Invalid or expired password reset token.")

        user.hashed_password = new_hashed_password
        await self.repository.db.commit()

        redis_key = f"blacklist:{token_payload.jti}"
        try:
            redis = await redis_client.get_client()
            was_set = await redis.set(redis_key, "revoked", ex=ttl, nx=True)
            if was_set is None:
                raise InvalidPasswordResetToken("Invalid or expired password reset token.")
        except InvalidPasswordResetToken:
            raise
        except Exception as e:
            logger.warning(f"reset_password: failed to blacklist consumed token: {e}")

        try:
            if not await invalidate_user_tokens(user.id):
                logger.error(
                    "reset_password: password reset but old sessions could not be "
                    "invalidated for user %s", user.id
                )
        except Exception as e:
            logger.error(f"Failed to invalidate user sessions after password reset success: {e}")

        return GenericMessage(
            message="Password reset successfully. Please log in with your new password."
        )
    
    def _build_user_data(self, user_in: UserCreate, role: UserRole) -> dict:
        """
        Normalize and hash user input, returning a dict ready for persistence.
        """
        return {
            "email": user_in.email.strip().lower(),
            "first_name": user_in.first_name.strip(),
            "middle_name": user_in.middle_name.strip() if user_in.middle_name else None,
            "last_name": user_in.last_name.strip(),
            "security_question": user_in.security_question.strip(),
            "hashed_password": get_password_hash(user_in.password),
            "hashed_security_answer": get_password_hash(user_in.security_answer.strip().lower()),
            "role": role,
            "status": UserStatus.PENDING,
        }
    
    async def create_user(self, user_in: UserCreate, background_tasks: BackgroundTasks):
        """
        Register a client account and send email verification.
        """
        user_data = self._build_user_data(user_in, role=UserRole.CLIENT)

        try:
            new_user = await self.repository.create(user_data)
            await self.repository.db.commit()
            await self.repository.db.refresh(new_user)
        except IntegrityError as exc:
            await self.repository.db.rollback()
            if "email" in str(exc.orig).lower():
                return GenericMessage(message="If the email is valid, instructions were sent.")
            raise

        await self._send_activation_email(new_user, background_tasks)
        return GenericMessage(message="If the email is valid, instructions were sent.")
    
    async def create_admin(self, user_in: UserCreate, background_tasks: BackgroundTasks):
        """
        Create an admin or client account and send email verification. (Admin only)
        """
        user_data = self._build_user_data(user_in, role=UserRole.ADMIN)

        try:
            new_user = await self.repository.create(user_data)
            await self.repository.db.commit()
            await self.repository.db.refresh(new_user)
        except IntegrityError as exc:
            await self.repository.db.rollback()
            if "email" in str(exc.orig).lower():
                raise ConflictException("Email already registered.")
            raise

        await self._send_activation_email(new_user, background_tasks)
        return GenericMessage(message="Account created. Activation email sent.")
    
    async def resend_activation(self, email: str, background_tasks: BackgroundTasks)-> GenericMessage:
        email = email.strip().lower()
        success_message = "If the account exists and is not active, a new activation email has been sent, you can try again in 1 minute."
        
        if await redis_client.is_rate_limited("resend_act", email):
            return GenericMessage(message=success_message)

        user = await self.repository.get_by_email(email)

        if not user or user.status != UserStatus.PENDING:
            return GenericMessage(message=success_message)

        await self._send_activation_email(user, background_tasks)

        return GenericMessage(message=success_message)

    async def _send_activation_email( self, user: User, background_tasks: BackgroundTasks)-> None:
        """
        Generate activation token and enqueue email sending.
        """
        token = create_verification_token(user.email)

        background_tasks.add_task(
            EmailService.send_activation_email,
            user.email,
            token,
            user.first_name,
            user.last_name
        )

    async def activate_account(self, token: str):
        """
        activate the user account.
        """
        email = verify_activation_token_email(token).strip().lower()
        user = await self.repository.get_by_email(email)

        if not user or user.status == UserStatus.DELETED:
            raise InvalidActivationToken("Invalid or expired activation token")

        if user.status == UserStatus.ACTIVE:
            return GenericMessage(message="Account already activated.")
        
        if user.status != UserStatus.PENDING:
            raise InvalidActivationToken("Invalid or expired activation token")

        await self.repository.activate(user)
        await self.repository.db.commit()
        await self.repository.db.refresh(user)

        return GenericMessage(message="Account successfully activated.")
    
    async def deactivate_user(self, user_id: int, current_admin_id: int):
        """
        Deactivate a user account (admin only).
        """
        user = await self.repository.get_by_id(user_id)
        if not user:
            raise EntityNotFoundException("User")

        if user.id == current_admin_id:
            raise PermissionDeniedException("Admins cannot deactivate their own account.")
        
        if user.status == UserStatus.DELETED:
            raise PermissionDeniedException("Cannot deactivate a deleted account.")

        if user.status != UserStatus.ACTIVE:
            return GenericMessage(message="User account is already inactive.")

        await self.repository.deactivate(user)
        await self.repository.db.commit()
        await self.repository.db.refresh(user)

        return GenericMessage(message="User account deactivated successfully.")
    
    async def soft_delete_user(self, user_id: int, current_admin_id: int):
        """
        Soft delete a user account (admin only).
        """
        user = await self.repository.get_by_id(user_id)
        if not user:
            raise EntityNotFoundException("User")

        if user.id == current_admin_id:
            raise PermissionDeniedException("Admins cannot delete their own account.")

        if user.status == UserStatus.DELETED:
            return GenericMessage(message="User account is already deleted.")

        await self.repository.soft_delete(user)
        await self.repository.db.commit()
        await self.repository.db.refresh(user)

        return GenericMessage(message="User account soft deleted successfully.")

    async def hard_delete_user(self, user_id: int, current_admin_id: int):
        """
        Permanently delete a user account (admin only).
        Requires the account to be soft deleted first.
        """
        user = await self.repository.get_by_id(user_id)
        if not user:
            raise EntityNotFoundException("User")

        if user.id == current_admin_id:
            raise PermissionDeniedException("Admins cannot permanently delete their own account.")

        if user.status != UserStatus.DELETED:
            raise PermissionDeniedException("User account must be soft deleted before permanent deletion.")

        logger.warning(
            "WARNING hard_delete_user: user_id=%s email=%s deleted_by=%s",
            user.id, user.email, current_admin_id
            )

        await self.repository.hard_delete(user)
        await self.repository.db.commit()

        return GenericMessage(message="User account permanently deleted.")
    
    async def restore_user(self, user_id: int, current_admin_id: int, background_tasks: BackgroundTasks):
        """
        Restore a soft deleted user account (admin only). Account will be inactive and require email reactivation.
        """
        user = await self.repository.get_by_id(user_id)
        if not user:
            raise EntityNotFoundException("User")

        if user.status != UserStatus.DELETED:
            return GenericMessage(message="User account is not deleted.")

        await self.repository.restore(user)
        await self.repository.db.commit()
        await self.repository.db.refresh(user)

        await self._send_activation_email(user, background_tasks)

        return GenericMessage(message="User account restored. Activation email sent.")
    
    async def reactivate_user(self, user_id: int, current_admin_id: int, background_tasks: BackgroundTasks):
        """
        Reactivate a disabled user account (admin only). Account will require email reactivation.
        """
        user = await self.repository.get_by_id(user_id)
        if not user:
            raise EntityNotFoundException("User")

        if user.id == current_admin_id:
            raise PermissionDeniedException("Admins cannot reactivate their own account.")
        
        if user.status == UserStatus.DELETED:
            raise PermissionDeniedException("Deleted users cannot be reactivated.")

        if user.status != UserStatus.DISABLED:
            return GenericMessage(message="User account is not disabled.")

        await self.repository.reactivate(user)
        await self.repository.db.commit()
        await self.repository.db.refresh(user)

        await self._send_activation_email(user, background_tasks)

        return GenericMessage(message="User account reactivated. Activation email sent.")