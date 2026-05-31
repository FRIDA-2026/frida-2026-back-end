from pydantic import BaseModel, Field
from typing import List, Any
from fastapi import Form

class MaskingConfig(BaseModel):
    method: str
    params: dict[str, Any] = Field(default_factory=dict)

class AnonymizationConfigRequest(BaseModel):
    columns: List[str]
    algorithm: str
    params: dict[str, Any] = Field(default_factory=dict)
 
class ProportionalRequest(BaseModel):
    columns: List[str]
    alpha: float = Field(gt=0, lt=1)

    @classmethod
    def as_form(cls, columns: List[str] = Form(...), alpha: float = Form(...)):
        obj = cls.model_construct(
            columns=parse_form_columns(columns),
            alpha=alpha,
        )
        return obj

class StructureAwareRequest(BaseModel):
    columns: List[str]
    p: int = Field(ge=0)
    q: int = Field(ge=0)

    @classmethod
    def as_form(cls, columns: List[str] = Form(...), p: int = Form(...), q: int = Form(...)):
        return cls.model_construct(
            columns=parse_form_columns(columns),
            p=p,
            q=q,
        )
    
class KAnonymityRequest(BaseModel):
    columns: List[str]
    k: int = Field(ge=2)
 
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

def parse_form_columns(columns: List[str]) -> List[str]:
    if len(columns) == 1 and "," in columns[0]:
            return [c.strip() for c in columns[0].split(",") if c.strip()]
    return [c.strip() for c in columns if c.strip()]