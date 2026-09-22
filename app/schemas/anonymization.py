import json
from typing import Any

from fastapi import Form
from pydantic import BaseModel, Field, ValidationError

from app.core.exceptions import ValidationException

EPSILON_MIN = 0.01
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
    epsilon: float = Field(ge=EPSILON_MIN, le=EPSILON_MAX)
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


class AnonymizeWithProfileRequest(BaseModel):
    columns: list[str]
    profile_id: int


class AnonymizeWithProfileResponse(BaseModel):
    task_id: str


class DFGaussRequest(BaseModel):
    columns: list[str]
    epsilon: float = Field(ge=EPSILON_MIN, le=EPSILON_MAX)
    delta: float = Field(gt=0, lt=1)
    bounds: dict[str, tuple[float, float]] | None = None

    @classmethod
    def as_form(
        cls,
        columns: list[str] = Form(...),
        epsilon: float = Form(...),
        delta: float = Form(1e-5),
        bounds: str | None = Form(None),
    ):
        try:
            parsed_bounds = json.loads(bounds) if bounds else None
        except json.JSONDecodeError as e:
            raise ValidationException(
                message="Invalid params for Gaussian DP.",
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
                delta=delta,
                bounds=parsed_bounds,
            )
        except ValidationError as e:
            raise ValidationException(
                message="Invalid params for Gaussian DP.",
                details=[
                    {
                        "field": ".".join(str(part) for part in error["loc"]) if error["loc"] else "unknown",
                        "message": error["msg"],
                    }
                    for error in e.errors()
                ],
            ) from e


class AnonymizationAlgorithmParam(BaseModel):
    name: str
    type: str | None = None
    required: bool | None = None
    description: str | None = None
    constraints: dict[str, Any] | None = None


class AnonymizationAlgorithmResponse(BaseModel):
    """A single anonymization algorithm as listed by GET /anonymization/algorithms."""

    name: str
    display_name: str | None = None
    description: str | None = None
    type: str | None = None
    params: list[AnonymizationAlgorithmParam] = Field(default_factory=list)
