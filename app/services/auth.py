import jwt
import logging
from datetime import datetime, timezone
from app.repositories.user import UserRepository
from app.schemas.auth.response import TokenResponse
from app.core.security import (
    verify_password, 
    create_access_token, 
    create_refresh_token,
    verify_token,
    invalidate_user_tokens,
    assert_token_not_invalidated
)
from app.core.exceptions import AuthenticationException
from app.core.config import settings
from app.models.user import UserStatus
from app.core.redis import redis_client
from app.schemas.common import GenericMessage

logger = logging.getLogger(__name__)

class AuthService:
    def __init__(self, repository: UserRepository):
        self.repository = repository

    async def authenticate_user(self, email: str, password: str) -> TokenResponse:
        user = await self.repository.get_by_email(email)

        if not user or not verify_password(password, user.hashed_password):
            raise AuthenticationException("Invalid email or password")
        
        if user.status == UserStatus.PENDING:
            raise AuthenticationException("Account not activated. Please check your email.")
        
        if user.status in (UserStatus.DISABLED, UserStatus.DELETED):
            raise AuthenticationException("Account is inactive. Please contact support.")
        
        if user.status != UserStatus.ACTIVE:
            raise AuthenticationException("Invalid email or password") # don't reveal that the user exists but is inactive
        
        access_token = create_access_token(subject=str(user.id), role=user.role)
        refresh_token = create_refresh_token(subject=str(user.id))
        
        return TokenResponse(
            access_token=access_token,
            refresh_token=refresh_token,
            token_type="bearer",
            access_token_expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60, # convert minutes to seconds
            refresh_token_expires_in=settings.REFRESH_TOKEN_EXPIRE_MINUTES * 60,
            role=user.role
        )

    async def logout(self, access_token: str) -> GenericMessage:
        """
        Invalidate all active sessions for the user by updating the
        'tokens_valid_after' timestamp in Redis.
        """
        now = int(datetime.now(timezone.utc).timestamp())
        user_id: int | None = None
        
        try:
            raw = jwt.decode(
                access_token,
                settings.ACCESS_TOKEN_SECRET_KEY,
                algorithms=[settings.ALGORITHM],
                options={"verify_exp": False},
            )
            user_id = int(raw["sub"])
        except Exception:
            pass 

        if user_id is not None:
            await invalidate_user_tokens(user_id)

        try:
            redis = await redis_client.get_client()
            try:
                payload = jwt.decode(
                    access_token, 
                    settings.ACCESS_TOKEN_SECRET_KEY, 
                    algorithms=[settings.ALGORITHM],
                    options={"verify_exp": False},
                )
                jti = payload.get("jti")
                exp = payload.get("exp")
                if jti and exp:
                    ttl = exp - now
                    if ttl > 0:
                        await redis.setex(f"blacklist:{jti}", ttl, "revoked")
            except jwt.PyJWTError:
                pass
        except Exception as e:
            logger.error(f"Redis error during logout jti blacklist: {e}")

        return GenericMessage(message="Successfully logged out")
    
    async def refresh_access_token(self, refresh_token: str) -> TokenResponse:
        # strict validation
        payload = verify_token(
            refresh_token,
            settings.REFRESH_TOKEN_SECRET_KEY,
            expected_type="refresh"
        )
        
        if payload.jti:
            try:
                redis = await redis_client.get_client()
                is_blacklisted = await redis.get(f"blacklist:{payload.jti}")
                if is_blacklisted:
                    raise AuthenticationException("Token revoked")
            except AuthenticationException:
                raise
            except Exception as e:
                logger.error(f"Redis error during refresh token validation: {e}")

        # user integrity check in the database
        user = await self.repository.get_by_id(int(payload.sub))
        if not user or user.status != UserStatus.ACTIVE:
            raise AuthenticationException("Could not validate credentials")
        
        if payload.iat is None:
            raise AuthenticationException("Invalid token")
        await assert_token_not_invalidated(user.id, payload.iat)
        
        # token rotation
        new_access_token = create_access_token(subject=str(user.id), role=user.role)
        new_refresh_token = create_refresh_token(subject=str(user.id))
        
        if payload.jti:
            try:
                redis = await redis_client.get_client()
                raw = jwt.decode(
                    refresh_token,
                    settings.REFRESH_TOKEN_SECRET_KEY,
                    algorithms=[settings.ALGORITHM],
                    options={"verify_exp": False},
                )
                exp = raw.get("exp")
                now = int(datetime.now(timezone.utc).timestamp())
                ttl = max(0, int(exp) - now) if exp else settings.REFRESH_TOKEN_EXPIRE_MINUTES * 60
                
                if ttl > 0:
                    await redis.setex(f"blacklist:{payload.jti}", ttl, "revoked")
            except Exception as e:
                logger.error(f"Redis error during old refresh token revocation: {e}")

        return TokenResponse(
            access_token=new_access_token,
            refresh_token=new_refresh_token,
            token_type="bearer",
            access_token_expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
            refresh_token_expires_in=settings.REFRESH_TOKEN_EXPIRE_MINUTES * 60,
            role=user.role
        )