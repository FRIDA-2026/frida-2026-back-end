from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from .base_repository import BaseRepository
from app.models.user import User, UserRole

class UserRepository(BaseRepository[User]):

    filterable_fields = ["email", "first_name", "last_name", "is_active", "role"]
    sortable_fields = ["id", "email", "first_name", "last_name", "role"]

    def __init__(self, db: AsyncSession):
        super().__init__(db, User)

    async def get_by_email(self, email: str) -> Optional[User]:
        """
        Get a single user by email.
        """
        query = select(self.model).where(self.model.email == email)
        result = await self.db.execute(query)
        return result.scalars().first()
    
    async def activate(self, user: User) -> User:
        user.is_active = True
        await self.db.flush()
        return user
    
    async def count_admins(self) -> int:
        result = await self.db.execute(
            select(func.count()).where(User.role == UserRole.ADMIN)
        )
        return result.scalar_one()
