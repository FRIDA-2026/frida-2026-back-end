from app.repositories.user import UserRepository
from app.api.v1.dependencies.query_params import QueryOptions
from app.schemas.pagination import PaginatedResponse
from app.core.exceptions import EntityNotFoundException
from app.schemas.user.request import UserUpdate

class UserService:
    def __init__(self, repository: UserRepository):
        self.repository = repository

    async def get_user_profile_by_id(self, user_id: int):
        """
        Get user profile by ID.
        """
        user = await self.repository.get_by_id(user_id)
        if not user:
            raise EntityNotFoundException(entity_name="User")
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
    
    
    async def update_user(self, user_id: int, user_data: UserUpdate):
        """
        Update user profile information.
        """
        user = await self.repository.get_by_id(user_id)
        if not user:
            raise EntityNotFoundException(entity_name="User")
        
        updated_data = user_data.model_dump(exclude_unset=True)
        updated_user = await self.repository.update(user, updated_data)

        await self.repository.db.commit()
        await self.repository.db.refresh(updated_user)

        return updated_user