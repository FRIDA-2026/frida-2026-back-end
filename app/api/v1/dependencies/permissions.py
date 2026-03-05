from fastapi import Depends
from typing import Annotated

from app.core.exceptions import AuthenticationException
from app.models.user import UserRole
from app.models.user import User
from .auth import CurrentUser

class RoleChecker:
    def __init__(self, allowed_roles: list[UserRole]):
        self.allowed_roles = allowed_roles

    def __call__(self, user: CurrentUser):
        if user.role not in self.allowed_roles:
            # Note: here, we raise an AuthenticationException instead of a ForbiddenException
            # to avoid leaking information about the existence of the user or their role.
            raise AuthenticationException(
                "Could not validate credentials"
            )
        return user
    
AdminRequired = Annotated[User, Depends(RoleChecker([UserRole.ADMIN]))]