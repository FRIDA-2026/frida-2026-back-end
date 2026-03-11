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
from app.models.user import User, UserRole
from fastapi import BackgroundTasks
from sqlalchemy.exc import IntegrityError
from app.core.security import get_password_hash, create_verification_token, verify_activation_token_email
from app.services.email import EmailService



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
    
    async def create_user(self, user_in: UserCreate, background_tasks: BackgroundTasks):
        """
        create user account and send email verification.
        """
        email = user_in.email.strip().lower()
        first_name = user_in.first_name.strip()
        middle_name = user_in.middle_name.strip() if user_in.middle_name else None
        last_name = user_in.last_name.strip()
        hashed_password = get_password_hash(user_in.password)
        normalized_answer = user_in.security_answer.strip().lower()
        hashed_answer = get_password_hash(normalized_answer)
        security_question = user_in.security_question.strip()

        user_data = user_in.model_dump( exclude={"password", "password_confirmation", "security_answer"})
        user_data.update({
            "email": email,
            "first_name": first_name,
            "middle_name": middle_name,
            "last_name": last_name,
            "hashed_password": hashed_password,
            "hashed_security_answer": hashed_answer,
            "security_question": security_question,
            "role": UserRole.CLIENT,
            "is_active": False,
        })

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
    
    async def create_user_debug(self, user_in: UserCreate):
        """
        Create user without email activation (development only).
        """
        email = user_in.email.strip().lower()
        first_name = user_in.first_name.strip()
        middle_name = user_in.middle_name.strip() if user_in.middle_name else None
        last_name = user_in.last_name.strip()
        hashed_password = get_password_hash(user_in.password)
        normalized_answer = user_in.security_answer.strip().lower()
        hashed_answer = get_password_hash(normalized_answer)

        user_data = user_in.model_dump(
            exclude={"password", "password_confirmation", "security_answer"}
        )

        user_data.update({
            "email": email,
            "first_name": first_name,
            "middle_name": middle_name,
            "last_name": last_name,
            "hashed_password": hashed_password,
            "hashed_security_answer": hashed_answer,
            "role": UserRole.CLIENT,
            "is_active": True,
        })

        try:
            new_user = await self.repository.create(user_data)
            await self.repository.db.commit()
            await self.repository.db.refresh(new_user)

        except IntegrityError:
            await self.repository.db.rollback()
            raise ConflictException("Email already registered")
        
        return new_user
    
    async def resend_activation(self, email: str, background_tasks: BackgroundTasks)-> GenericMessage:
        """
        Resend activation email if account exists and is not active.
        """
        email = email.strip().lower()
        user = await self.repository.get_by_email(email)

        if not user or user.is_active:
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
            token
        )

    async def activate_account(self, token: str):
        """
        activate the user account.
        """
        email = verify_activation_token_email(token).strip().lower()

        user = await self.repository.get_by_email(email)
        if not user:
            raise InvalidActivationToken("Invalid or expired activation token")

        if user.is_active:
            return GenericMessage(message="Account already activated.")

        await self.repository.activate(user)
        await self.repository.db.commit()
        await self.repository.db.refresh(user)

        return GenericMessage(message="Account successfully activated.")
    
    async def promote_to_admin(self, user_id: int):
        """
        promote a user to admin. (ONLY ADMINS CAN MAKE THIS).
        """

        user = await self.repository.get_by_id(user_id)

        if not user:
            raise EntityNotFoundException("User")

        if user.role == UserRole.ADMIN:
            return GenericMessage(message="User is already admin")
        
        await self.repository.update_role(user, UserRole.ADMIN)
        await self.repository.db.commit()
        await self.repository.db.refresh(user)

        return GenericMessage(message="User promoted to admin")

    async def demote_admin(self, user_id: int, current_admin_id: int):
        """
        demote a admin to client. (ONLY ADMINS CAN MAKE THIS).
        """

        user = await self.repository.get_by_id(user_id)

        if not user:
            raise EntityNotFoundException("User")

        if user.role != UserRole.ADMIN:
            return GenericMessage(message="User is not an admin")

        if user.id == current_admin_id:
            raise PermissionDeniedException("Admins cannot remove their own admin privileges")

        admin_count = await self.repository.count_admins()

        if admin_count <= 1:
            raise PermissionDeniedException("Cannot remove the last admin")

        await self.repository.update_role(user, UserRole.CLIENT)
        await self.repository.db.commit()
        await self.repository.db.refresh(user)

        return GenericMessage(message="Admin privileges removed")
    
    