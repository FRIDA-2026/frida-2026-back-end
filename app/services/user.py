from fastapi import HTTPException, status
from app.repositories.user import UserRepository

class UserService:
    def __init__(self, repository: UserRepository):
        self.repository = repository