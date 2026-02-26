from typing import Annotated
from fastapi import Depends
from .repositories import UserRepositoryDep
from app.services.auth import AuthService
from app.services.user import UserService


def get_auth_service(user_repository: UserRepositoryDep) -> AuthService:
    return AuthService(user_repository)


def get_user_service(user_repository: UserRepositoryDep) -> UserService:
    return UserService(user_repository)


AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]
UserServiceDep = Annotated[UserService, Depends(get_user_service)]