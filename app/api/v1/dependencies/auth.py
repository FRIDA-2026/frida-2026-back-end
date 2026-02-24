from typing import Annotated
from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.ext.asyncio import AsyncSession
from jwt.exceptions import InvalidTokenError
from pydantic import ValidationError
import jwt

from app.core.database import get_db
from app.core.config import settings
from app.schemas.token import TokenPayload
from app.models.user import User
from app.core.exceptions import AuthenticationException


reusable_oauth2 = OAuth2PasswordBearer(
    tokenUrl=f"{settings.API_V1_STR}/auth/login/access-token"
)

SessionDep = Annotated[AsyncSession, Depends(get_db)]
TokenDep = Annotated[str, Depends(reusable_oauth2)]

# To complete
# Note: We should avoid future loopholes by implementing
# as soon as possible the database lookup for the user in 
# this function, instead of just returning the "sub" field from the token payload.
# We should also verify if the user exists and is_active before returning it.
async def get_current_user(session: SessionDep, token: TokenDep) -> str: # this "str" should be changed to "User" when fully implemented
    try:
        payload = jwt.decode(
            token, settings.ACCESS_TOKEN_SECRET_KEY, algorithms=[settings.ALGORITHM]
        )
        token_data = TokenPayload(**payload)

        if token_data.type != "access":
            raise AuthenticationException("Invalid token type")
    except (InvalidTokenError, ValidationError):
        raise AuthenticationException("Could not validate credentials")

    return token_data.sub