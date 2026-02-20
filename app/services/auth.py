from fastapi import HTTPException, status
from app.repositories.user import UserRepository

class AuthService:
    def __init__(self, repository: UserRepository):
        self.repository = repository