import secrets

import polars as pl
from pydantic import BaseModel, Field

from app.services.strategies.base import MaskingStrategy, register_strategy


class PseudonymizationParams(BaseModel):
    token_length: int = Field(default=16, ge=4, le=64)


@register_strategy("pseudonymization")
class PseudonymizationMasking(MaskingStrategy):
    params_schema = PseudonymizationParams

    metadata = {
        "display_name": "Pseudonymization",
        "description": "Replaces each value with a unique random token (no cross-row linkability)",
        "params": [
            {
                "name": "token_length",
                "type": "int",
                "required": False,
                "default": 16,
                "description": "Length of the generated token in characters",
                "constraints": {"ge": 4, "le": 64},
            },
        ],
    }

    def __init__(self, token_length: int = 16):
        self.token_length = token_length

    def apply(self, value: str) -> str:
        # ponytail: per-cell random token via Python map_elements; vectorized hashing
        # would be faster but loses the per-record randomness requirement.
        if value is None or value == "":
            return value
        return secrets.token_urlsafe(self.token_length)[: self.token_length]

    def apply_expr(self, col: pl.Expr) -> pl.Expr:
        return col.cast(pl.Utf8).map_elements(self.apply, return_dtype=pl.Utf8)
