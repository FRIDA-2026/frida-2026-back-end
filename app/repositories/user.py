from sqlalchemy.ext.asyncio import AsyncSession
from .base_repository import BaseRepository
from app.models.user import User

class UserRepository(BaseRepository[User]):

    filterable_fields = ["example1", "example2"]
    sortable_fields = ["example1", "example2"]

    def __init__(self, db: AsyncSession):
        super().__init__(db, User)   