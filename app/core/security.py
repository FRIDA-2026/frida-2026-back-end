import jwt
from datetime import datetime, timedelta, timezone
from pwdlib import PasswordHash
from app.core.config import settings

# Argon2 configuration via pwdlib
# note: the recommended algorithm might change if the package version is updated
password_hash = PasswordHash.recommended()


def create_access_token(subject: str, role: str) -> str:
    """
    Generates a JWT token.
    """
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES
    )
    to_encode = {
        "exp": expire, 
        "sub": str(subject),
        "role": role,
        "type": "access"}
    encoded_jwt = jwt.encode(
        to_encode, settings.ACCESS_TOKEN_SECRET_KEY, algorithm=settings.ALGORITHM
    )
    return encoded_jwt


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
    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.REFRESH_TOKEN_EXPIRE_MINUTES
    )
    to_encode = {"exp": expire, "sub": str(subject), "type": "refresh"}
    encoded_jwt = jwt.encode(
        to_encode, settings.REFRESH_TOKEN_SECRET_KEY, algorithm=settings.ALGORITHM
    )
    return encoded_jwt