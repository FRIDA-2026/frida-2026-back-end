from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class PeerAdminCreateRequest(BaseModel):
    user_id: int
    name: str = Field(..., max_length=255)
    region: str | None = Field(None, max_length=50)
    tier: str | None = Field(None, max_length=50)


class PeerAdminResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int
    name: str
    region: str | None
    tier: str | None
    status: str
    created_at: datetime


class PeerActivationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    api_token: str
    status: str
