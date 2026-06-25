from typing import Optional
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from .base_repository import BaseRepository
from app.models.user import User, UserStatus
from datetime import datetime, timezone
from app.schemas.pagination import QueryOptions

class UserRepository(BaseRepository[User]):

    filterable_fields = ["email", "first_name", "last_name", "status", "role"]
    sortable_fields = ["id", "email", "first_name", "last_name", "role", "status"]

    def __init__(self, db: AsyncSession):
        super().__init__(db, User)

    async def list(self, options: QueryOptions):
        query = select(self.model)
        
        status_filtered = any( key.startswith("status__") for key in options.filters )
        
        if not status_filtered:
            query = query.where(self.model.status == UserStatus.ACTIVE)
        
        query = self.apply_filters(query, options.filters)
        query = self.apply_sorting(query, options.sort_by, options.order)
        return await self.paginate(query, options.limit, options.offset)

    async def get_by_email(self, email: str) -> Optional[User]:
        """
        Get a single user by email.
        """
        query = select(self.model).where(self.model.email == email)
        result = await self.db.execute(query)
        return result.scalars().first()
    
    async def activate(self, user: User) -> User:
        user.status = UserStatus.ACTIVE
        await self.db.flush()
        return user
    
    async def deactivate(self, user: User) -> User:
        user.status = UserStatus.DISABLED
        await self.db.flush()
        return user
    
    async def soft_delete(self, user: User) -> User:
        user.deleted_at = datetime.now(timezone.utc)
        user.status = UserStatus.DELETED
        await self.db.flush()
        return user
    
    async def hard_delete(self, user: User) -> None:
        await self.db.delete(user)
        await self.db.flush()

    async def restore(self, user: User) -> User:
        user.deleted_at = None
        user.status = UserStatus.PENDING
        await self.db.flush()
        return user
    
    async def reactivate(self, user: User) -> User:
        user.status = UserStatus.PENDING
        await self.db.flush()
        return user
    
    async def update_password(self, user: User, hashed_password: str) -> User:
        user.hashed_password = hashed_password
        await self.db.flush()
        return user
