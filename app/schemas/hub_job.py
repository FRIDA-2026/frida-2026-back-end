import json
from datetime import datetime
from typing import Any

from fastapi import Form
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.exceptions import ValidationException


class HubJobConstraints(BaseModel):
    region: str | None = Field(None, max_length=50)
    tier: str | None = Field(None, max_length=50)
    whitelist: list[int] | None = None


class HubJobCreateRequest(BaseModel):
    dataset_id: int
    columns: list[str]
    algorithm: str = Field(..., max_length=100)
    params: dict[str, Any] = Field(default_factory=dict)
    constraints: HubJobConstraints = Field(default_factory=HubJobConstraints)

    @classmethod
    def as_form(
        cls,
        dataset_id: int = Form(...),
        columns: str = Form(...),
        algorithm: str = Form(...),
        params: str = Form("{}"),
        constraints: str | None = Form(None),
    ):
        column_list = [c.strip() for c in columns.split(",") if c.strip()]
        try:
            parsed_params = json.loads(params) if params else {}
        except json.JSONDecodeError as e:
            raise ValidationException(
                message="Invalid params JSON.",
                details=[{"field": "params", "message": str(e)}],
            ) from e

        parsed_constraints = HubJobConstraints()
        if constraints:
            try:
                parsed_constraints = HubJobConstraints.model_validate_json(constraints)
            except ValidationError as e:
                raise ValidationException(
                    message="Invalid constraints JSON.",
                    details=[{"field": "constraints", "message": str(e)}],
                ) from e

        return cls(
            dataset_id=dataset_id,
            columns=column_list,
            algorithm=algorithm,
            params=parsed_params,
            constraints=parsed_constraints,
        )


class HubJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    dataset_id: int
    owner_user_id: int
    method: str
    columns: list[str]
    constraints: dict[str, Any] | None
    status: str
    total_batches: int | None
    completed_batches: int
    created_at: datetime


class HubBatchConfig(BaseModel):
    method: str
    params: dict[str, Any]
    columns: list[str]


class HubBatchPayload(BaseModel):
    batch_id: int
    job_id: int
    sequence_number: int
    config: HubBatchConfig
    csv: str


class HubBatchResultRequest(BaseModel):
    csv: str
