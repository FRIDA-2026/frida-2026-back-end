from pydantic import BaseModel, EmailStr

class ResendActivationRequest(BaseModel):
    email: EmailStr

class GenericMessage(BaseModel):
    message: str

class ActivateAccountRequest(BaseModel):
    token: str
