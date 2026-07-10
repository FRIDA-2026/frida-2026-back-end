import json
from pydantic import BaseModel, Field, ValidationError
from typing import List, Any
from fastapi import Form

from app.core.exceptions import ValidationException

EPSILON_MAX = 20.0

class MaskingConfig(BaseModel):
    method: str
    params: dict[str, Any] = Field(default_factory=dict)

class AnonymizationConfigRequest(BaseModel):
    columns: List[str]
    algorithm: str
    params: dict[str, Any] = Field(default_factory=dict)
 
class ProportionalRequest(BaseModel):
    columns: List[str]
    alpha: float

    @classmethod
    def as_form(cls, columns: List[str] = Form(...), alpha: float = Form(...)):
        obj = cls.model_construct(
            columns=parse_form_columns(columns),
            alpha=alpha,
        )
        return obj

class StructureAwareRequest(BaseModel):
    columns: List[str]
    p: int
    q: int

    @classmethod
    def as_form(cls, columns: List[str] = Form(...), p: int = Form(...), q: int = Form(...)):
        return cls.model_construct(
            columns=parse_form_columns(columns),
            p=p,
            q=q,
        )
    
class KAnonymityRequest(BaseModel):
    columns: List[str]
    k: int
 
    @classmethod
    def as_form(
        cls,
        columns: List[str] = Form(...),
        k: int = Form(...),
    ):
        return cls.model_construct(
            columns=parse_form_columns(columns),
            k=k,
        )

class DifferentialPrivacyRequest(BaseModel):
    columns: List[str]
    epsilon: float = Field(gt=0, le=EPSILON_MAX)
    # Optional public, data-independent bounds per numeric column.
    bounds: dict[str, tuple[float, float]] | None = None

    @classmethod
    def as_form(
        cls,
        columns: List[str] = Form(...),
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

def parse_form_columns(columns: List[str]) -> List[str]:
    if len(columns) == 1 and "," in columns[0]:
            return [c.strip() for c in columns[0].split(",") if c.strip()]
    return [c.strip() for c in columns if c.strip()]