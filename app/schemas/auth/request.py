from pydantic import BaseModel, EmailStr


class LoginRequest(BaseModel):
    model_config = {
        "extra": "forbid",
    }

    email: EmailStr
    password: str


class RefreshTokenRequest(BaseModel):
    model_config = {
        "extra": "forbid",
    }

    refresh_token: str
