from typing import Annotated
from fastapi import Depends
from .database import SessionDep
from app.repositories.user import UserRepository

def get_user_repository(session: SessionDep) -> UserRepository:
    return UserRepository(session)

UserRepositoryDep = Annotated[UserRepository, Depends(get_user_repository)]