from app.repositories.user import UserRepository
from app.api.v1.dependencies.query_params import QueryOptions
from app.schemas.pagination import PaginatedResponse
from app.schemas.common import GenericMessage
from app.core.exceptions import (
    EntityNotFoundException,
    PermissionDeniedException,
    InvalidActivationToken,
    ConflictException
)
from app.schemas.user.request import UserUpdate, UserCreate
from app.models.user import User, UserRole, UserStatus
from fastapi import BackgroundTasks
from sqlalchemy.exc import IntegrityError
from app.core.security import get_password_hash, create_verification_token, verify_activation_token_email
from app.services.email import EmailService
import logging
from app.core.config import settings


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
        """
        Resend activation email if account exists and is not active.
        """
        email = email.strip().lower()
        user = await self.repository.get_by_email(email)

        if not user or user.status != UserStatus.PENDING:
            return GenericMessage(message="If the account exists and is not active, a new activation email has been sent.")

        await self._send_activation_email(user, background_tasks)

        return GenericMessage(message="If the account exists and is not active, a new activation email has been sent.")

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
    
    async def get_activation_redirect_url(self, token: str | None) -> str:
        """
        Activate account via email link and return the appropriate redirect URL.
        """
        if not token or not token.strip():
            return f"{settings.FRONTEND_URL}/login?activated=error"

        try:
            await self.activate_account(token)
            return f"{settings.FRONTEND_URL}/login?activated=true"

        except Exception as e:
            if "already activated" in str(e).lower():
                return f"{settings.FRONTEND_URL}/login?activated=true"
            return f"{settings.FRONTEND_URL}/login?activated=error"
    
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