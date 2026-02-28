from typing import Annotated
from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer
from jwt.exceptions import InvalidTokenError
from pydantic import ValidationError
import jwt

from app.core.config import settings
from app.schemas.token import TokenPayload
from app.models.user import User
from app.core.exceptions import AuthenticationException
from .repositories import UserRepositoryDep


reusable_oauth2 = OAuth2PasswordBearer(
    tokenUrl=f"{settings.API_V1_STR}/auth/login/access-token"
)

TokenDep = Annotated[str, Depends(reusable_oauth2)]


async def get_current_user(token: TokenDep, user_repository: UserRepositoryDep) -> User:
    try:
        payload = jwt.decode(
            token, settings.ACCESS_TOKEN_SECRET_KEY, algorithms=[settings.ALGORITHM]
        )
        token_data = TokenPayload(**payload)

        if token_data.type != "access":
            raise AuthenticationException("Invalid token type")
    except (InvalidTokenError, ValidationError):
        raise AuthenticationException("Could not validate credentials")

    # Database lookup to ensure user exists and is active
    user = await user_repository.get_by_id(int(token_data.sub))

    # Validation to ensure user exists and is active
    if not user or not user.is_active:
        raise AuthenticationException("Could not validate credentials")

    return user

CurrentUser = Annotated[User, Depends(get_current_user)]