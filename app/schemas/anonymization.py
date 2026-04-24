from pydantic import BaseModel, Field
from typing import List, Any

class MaskingConfig(BaseModel):
    method: str
    params: dict[str, Any] = Field(default_factory=dict)
 
class ProportionalRequest(BaseModel):
    columns: List[str]
    alpha: float = Field(gt=0, lt=1)
 
class StructureAwareRequest(BaseModel):
    columns: List[str]
    p: int = Field(ge=0)
    q: int = Field(ge=0)

class AnonymizationConfigRequest(BaseModel):
    columns: List[str]
    algorithm: str
    params: dict[str, Any] = Field(default_factory=dict)