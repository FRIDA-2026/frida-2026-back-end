import jwt
import uuid
from datetime import datetime, timedelta, timezone
from pwdlib import PasswordHash
from app.core.config import settings
from app.schemas.token import TokenPayload
from app.core.exceptions import AuthenticationException
import logging
from app.core.redis import redis_client

logger = logging.getLogger(__name__)

# Argon2 configuration via pwdlib
# note: the recommended algorithm might change if the package version is updated
password_hash = PasswordHash.recommended()

def _generate_jwt(payload: TokenPayload, expires_delta: timedelta, secret_key: str) -> str:
    """
    Generates a JWT token with the given payload and expiration time.
    """
    now = datetime.now(timezone.utc)
    expire = now + expires_delta
    to_encode = {
        "exp": int(expire.timestamp()),
        "iat": int(now.timestamp()),
        "sub": payload.sub,
        "type": payload.type,
        "jti": str(uuid.uuid4()),
        **({"role": payload.role} if payload.role else {}) # include role only if it's present
    }
    encoded_jwt = jwt.encode(to_encode, secret_key, algorithm=settings.ALGORITHM)
    return encoded_jwt


def create_access_token(subject: str, role: str) -> str:
    """
    Generates a JWT token.
    """
    return _generate_jwt(
        TokenPayload(sub=str(subject), role=role, type="access"),
        timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES),
        settings.ACCESS_TOKEN_SECRET_KEY
    )


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    Verifies if the plain_password and hashed_password match.
    """
    return password_hash.verify(plain_password, hashed_password)


def get_password_hash(password: str) -> str:
    """
    Gets password hash.
    """
    return password_hash.hash(password)


def create_refresh_token(subject: str) -> str:
    """
    Generates a Refresh JWT token.
    Note: the refresh token does not include the "role" field,
    as it is only used to obtain new access tokens.
    """
    return _generate_jwt(
        TokenPayload(sub=str(subject), type="refresh"),
        timedelta(minutes=settings.REFRESH_TOKEN_EXPIRE_MINUTES),
        settings.REFRESH_TOKEN_SECRET_KEY
    )


def verify_token(token: str, secret_key: str, expected_type: str) -> TokenPayload:
    try:
        payload = jwt.decode(
            token, 
            secret_key, 
            algorithms=[settings.ALGORITHM],
            options={"require": ["exp", "sub", "type", "jti"]}
        )
        if payload.get("type") != expected_type:
            raise AuthenticationException("Invalid token type")
        
        return TokenPayload(
            sub=payload["sub"],
            role=payload.get("role"),
            type=payload["type"],
            jti=payload.get("jti"),
            iat=payload.get("iat"),
            exp=payload.get("exp"),
        )
    except jwt.ExpiredSignatureError:
        label = expected_type.replace("_", " ").capitalize()
        raise AuthenticationException(f"{label} token expired")
    except jwt.PyJWTError:
        raise AuthenticationException("Invalid token")
    
def create_verification_token(email: str) -> str:
    """
    Generate a JWT token for email activation.
    """
    return _generate_jwt(
        TokenPayload(
            sub=email,
            type="email_verification"
        ),
        timedelta(hours=24),
        settings.EMAIL_TOKEN_SECRET_KEY
    )

def verify_activation_token_email(token: str) -> str:
    payload = verify_token(
        token,
        settings.EMAIL_TOKEN_SECRET_KEY,
        "email_verification"
    )

    return payload.sub

def create_password_reset_token(email: str) -> str:
    """
    Generate a JWT token for password reset.
    Expires in 1 hour.
    """
    return _generate_jwt(
        TokenPayload(
            sub=email,
            type="password_reset"
        ),
        timedelta(hours=1),
        settings.EMAIL_TOKEN_SECRET_KEY
    )
 
 
def verify_password_reset_token(token: str) -> str:
    """
    Verify a password reset token and return the email (sub).
    Raises AuthenticationException if invalid or expired.
    """
    payload = verify_token(
        token,
        settings.EMAIL_TOKEN_SECRET_KEY,
        "password_reset"
    )
    return payload.sub

async def revoke_jwt(raw_token: str, secret_key: str) -> None:
    """
    Decode a raw JWT and add its jti
    to the Redis blacklist until the token's natural expiry.
 
    Silently skips if the token is already expired, malformed, or
    if Redis is unavailable
    """
    try:
        payload = jwt.decode(
            raw_token,
            secret_key,
            algorithms=[settings.ALGORITHM],
            options={"verify_exp": False},
        )
        jti = payload.get("jti")
        exp = payload.get("exp")
 
        if not jti or not exp:
            return
 
        now = int(datetime.now(timezone.utc).timestamp())
        ttl = exp - now
 
        if ttl <= 0:
            return 
 
        redis = await redis_client.get_client()
        await redis.setex(f"blacklist:{jti}", ttl, "revoked")
 
    except Exception:
        logger.error("Failed to revoke token", exc_info=True)
 
 
async def revoke_user_tokens(access_token: str, refresh_token: str) -> None:
    """
    Revoke both access and refresh tokens for a user.
    Convenience wrapper around revoke_jwt.
    """
    await revoke_jwt(access_token, settings.ACCESS_TOKEN_SECRET_KEY)
    await revoke_jwt(refresh_token, settings.REFRESH_TOKEN_SECRET_KEY)

async def invalidate_user_tokens(user_id: int) -> bool:
    """
    Record the current timestamp in Redis under 'tokens_valid_after:{user_id}'.

    Any token whose 'iat' (issued-at) is older than this value will be
    rejected by get_current_user, effectively invalidating all previously
    issued tokens for that user without touching the database.

    Returns True on success, False if Redis was unavailable so callers can
    decide how to react (log, degrade, etc.).
    """
    _TOKENS_VALID_AFTER_TTL = settings.REFRESH_TOKEN_EXPIRE_MINUTES * 60 + 3600
    try:
        now = datetime.now(timezone.utc).timestamp()
        redis = await redis_client.get_client()
        await redis.setex(
            f"tokens_valid_after:{user_id}",
            _TOKENS_VALID_AFTER_TTL,
            str(now),
        )
        return True
    except Exception:
        logger.error("Failed to set tokens_valid_after for user %s", user_id, exc_info=True)
        return False
 
 
async def assert_token_not_invalidated(user_id: int, token_iat: int) -> None:
    """
    Raise AuthenticationException if the token was issued before the
    'tokens_valid_after' timestamp recorded for this user.
    """
    try:
        redis = await redis_client.get_client()
        raw = await redis.get(f"tokens_valid_after:{user_id}")
        if raw and token_iat < int(float(raw)):
            raise AuthenticationException("Token revoked")
    except AuthenticationException:
        raise
    except Exception as e:
        logger.critical(f"Redis error while checking tokens_valid_after for user {user_id}: {e}", exc_info=True)
        raise AuthenticationException("Authentication service temporarily unavailable.")