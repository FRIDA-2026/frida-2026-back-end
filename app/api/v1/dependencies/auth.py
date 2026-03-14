from typing import Annotated
from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer
from app.models.user import UserStatus
from app.core.config import settings
from app.models.user import User
from app.core.security import verify_token
from app.core.exceptions import AuthenticationException
from .repositories import UserRepositoryDep


reusable_oauth2 = OAuth2PasswordBearer(
    tokenUrl=f"{settings.API_V1_STR}/auth/login/access-token"
)

TokenDep = Annotated[str, Depends(reusable_oauth2)]


async def get_current_user(token: TokenDep, user_repository: UserRepositoryDep) -> User:
    token_data = verify_token(
        token=token,
        secret_key=settings.ACCESS_TOKEN_SECRET_KEY,
        expected_type="access"
    )

    user = await user_repository.get_by_id(int(token_data.sub))

    if not user or user.status != UserStatus.ACTIVE:
        raise AuthenticationException("Could not validate credentials")
    
    return user

CurrentUser = Annotated[User, Depends(get_current_user)]