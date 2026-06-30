from typing import Annotated
import logging
from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer
from app.api.v1.dependencies.database import SessionDep
from app.models.user import UserStatus, User
from app.core.config import settings
from app.core.security import verify_token
from app.core.exceptions import AuthenticationException
from app.core.redis import redis_client
from app.repositories.user import UserRepository
from app.core.security import assert_token_not_invalidated

logger = logging.getLogger(__name__)


reusable_oauth2 = OAuth2PasswordBearer(
    tokenUrl=f"{settings.API_V1_STR}/auth/login/access-token"
)

TokenDep = Annotated[str, Depends(reusable_oauth2)]


async def get_current_user(token: TokenDep, session: SessionDep) -> User:
    user_repository = UserRepository(session)
    token_data = verify_token(
        token=token,
        secret_key=settings.ACCESS_TOKEN_SECRET_KEY,
        expected_type="access"
    )
    
    if token_data.jti:
        try:
            redis = await redis_client.get_client()
            is_blacklisted = await redis.get(f"blacklist:{token_data.jti}")
            if is_blacklisted:
                raise AuthenticationException("Token revoked")
        except AuthenticationException:
            raise
        except Exception as e:
            logger.error(f"Redis error during token validation: {e}")

    try:
        user_id = int(token_data.sub)
    except (ValueError, TypeError):
        raise AuthenticationException("Could not validate credentials")

    user = await user_repository.get_by_id(user_id)

    if not user or user.status != UserStatus.ACTIVE:
        raise AuthenticationException("Could not validate credentials")
    
    token_iat = token_data.iat
    if token_iat is None:
        raise AuthenticationException("Invalid token")
    await assert_token_not_invalidated(user_id, token_iat)

    return user

CurrentUser = Annotated[User, Depends(get_current_user)]