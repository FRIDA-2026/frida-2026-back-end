from app.repositories.user import UserRepository

class UserService:
    def __init__(self, repository: UserRepository):
        self.repository = repository

    #TODO
    async def list_users(self, params, filters):
        return await self.repository.list(params, filters)
    