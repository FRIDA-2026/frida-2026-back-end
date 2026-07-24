from pydantic import BaseModel, EmailStr


class ResendActivationRequest(BaseModel):
    email: EmailStr


class ActivateAccountRequest(BaseModel):
    token: str
