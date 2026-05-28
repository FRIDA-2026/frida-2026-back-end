import jwt
import uuid
import uuid
from datetime import datetime, timedelta, timezone
from pwdlib import PasswordHash

from app.core.config import settings
from app.schemas.token import TokenPayload
from app.core.exceptions import AuthenticationException

# Argon2 configuration via pwdlib
# note: the recommended algorithm might change if the package version is updated
password_hash = PasswordHash.recommended()


def _generate_jwt(payload: TokenPayload, expires_delta: timedelta, secret_key: str) -> str:
    """
    Generates a JWT token with the given payload and expiration time.
    """
    expire = datetime.now(timezone.utc) + expires_delta
    to_encode = {
        "exp": int(expire.timestamp()),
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
            jti=payload.get("jti")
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