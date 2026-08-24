import json
from enun import Enum
from typing import Any

from fastapi import Form
from pydantic import BaseModel, Field, ValidationError

from app.core.exceptions import ValidationException

EPSILON_MAX = 20.0


class MaskingConfig(BaseModel):
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class AnonymizationConfigRequest(BaseModel):
    columns: list[str]
    algorithm: str
    params: dict[str, Any] = Field(default_factory=dict)


class ProportionalRequest(BaseModel):
    columns: list[str]
    alpha: float

    @classmethod
    def as_form(cls, columns: list[str] = Form(...), alpha: float = Form(...)):
        obj = cls.model_construct(
            columns=parse_form_columns(columns),
            alpha=alpha,
        )
        return obj


class StructureAwareRequest(BaseModel):
    columns: list[str]
    p: int
    q: int

    @classmethod
    def as_form(cls, columns: list[str] = Form(...), p: int = Form(...), q: int = Form(...)):
        return cls.model_construct(
            columns=parse_form_columns(columns),
            p=p,
            q=q,
        )


class KAnonymityRequest(BaseModel):
    columns: list[str]
    k: int

    @classmethod
    def as_form(
        cls,
        columns: list[str] = Form(...),
        k: int = Form(...),
    ):
        return cls.model_construct(
            columns=parse_form_columns(columns),
            k=k,
        )


class DifferentialPrivacyRequest(BaseModel):
    columns: list[str]
    epsilon: float = Field(gt=0, le=EPSILON_MAX)
    # Optional public, data-independent bounds per numeric column.
    bounds: dict[str, tuple[float, float]] | None = None

    @classmethod
    def as_form(
        cls,
        columns: list[str] = Form(...),
        epsilon: float = Form(...),
        bounds: str | None = Form(None),
    ):
        try:
            parsed_bounds = json.loads(bounds) if bounds else None
        except json.JSONDecodeError as e:
            raise ValidationException(
                message="Invalid params for Differential Privacy.",
                details=[
                    {
                        "field": "bounds",
                        "message": 'bounds must be valid JSON, e.g. {"age": [0, 120]}',
                    }
                ],
            ) from e
        try:
            return cls(
                columns=parse_form_columns(columns),
                epsilon=epsilon,
                bounds=parsed_bounds,
            )
        except ValidationError as e:
            raise ValidationException(
                message="Invalid params for Differential Privacy.",
                details=[
                    {
                        "field": ".".join(str(part) for part in error["loc"]) if error["loc"] else "unknown",
                        "message": error["msg"],
                    }
                    for error in e.errors()
                ],
            ) from e


def parse_form_columns(columns: list[str]) -> list[str]:
    if len(columns) == 1 and "," in columns[0]:
        return [c.strip() for c in columns[0].split(",") if c.strip()]
    return [c.strip() for c in columns if c.strip()]


# 1. Enforcing snake_case for strategies
class StrategyEnum(str, Enum):
    proportional = "proportional"
    structure_aware = "structure_aware"
    k_anonymity = "k_anonymity"
    differential_privacy = "differential_privacy"


# 2. Schema for overrides (using 'strategy' instead of the old 'method')
class ColumnOverride(BaseModel):
    strategy: StrategyEnum
    params: dict[str, float]


# 3. The main payload for Guided mode
class AnonymizeWithProfileRequest(BaseModel):
    columns: list[str]
    profile_id: int
    overrides: dict[str, ColumnOverride] = Field(default_factory=dict)


# 4. The expected response: only the task_id so the screen does not block
class AnonymizeWithProfileResponse(BaseModel):
    task_id: str
