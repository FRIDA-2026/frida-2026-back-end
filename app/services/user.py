from app.repositories.user import UserRepository
from app.api.v1.dependencies.query_params import QueryOptions
from app.schemas.pagination import PaginatedResponse
from app.core.exceptions import EntityNotFoundException

class UserService:
    def __init__(self, repository: UserRepository):
        self.repository = repository

    async def get_user_profile_by_id(self, user_id: int):
        user = await self.repository.get_by_id(user_id)
        if not user:
            raise EntityNotFoundException(entity_name="User")
        return user
    
    
    async def list_users(self, options: QueryOptions):
        total, users = await self.repository.list(options)

        return PaginatedResponse(
            total=total,
            limit=options.limit,
            offset=options.offset,
            items=users
        )