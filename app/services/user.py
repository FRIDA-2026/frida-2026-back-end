from app.repositories.user import UserRepository
from app.api.v1.dependencies.query_params import QueryOptions
from app.schemas.pagination import PaginatedResponse

class UserService:
    def __init__(self, repository: UserRepository):
        self.repository = repository

    #TODO
    
    async def list_users(self, options: QueryOptions):
        total, users = await self.repository.list(options)

        return PaginatedResponse(
            total=total,
            limit=options.limit,
            offset=options.offset,
            items=users
        )
    