import math
from app.services.strategies.base import MaskingStrategy, register_strategy
import polars as pl
from pydantic import BaseModel, Field

class ProportionalParams(BaseModel):
    alpha: float = Field(gt=0, lt=1)

@register_strategy("proportional")
class ProportionalMasking(MaskingStrategy):

    params_schema = ProportionalParams

    metadata = {
        "display_name": "Proportional Masking",
        "description": "Masks a portion of the characters in the value, preserving a proportion of characters according to the alpha parameter.",
        "params": [
            {
                "name": "alpha",
                "type": "float",
                "required": True,
                "description": "Character ratio to preserve",
                "constraints": {"gt": 0, "lt": 1}
            }
        ]
    }

    def __init__(self, alpha: float):
        self.alpha = alpha

    def apply(self, value: str) -> str:
        if value is None or value == "":
            return value

        result = []
        for i, char in enumerate(value):
            if math.floor((i + 1) * self.alpha) > math.floor(i * self.alpha):
                result.append(char)
            else:
                result.append("*")

        return "".join(result)
    
    def apply_expr(self, col: pl.Expr) -> pl.Expr:
        # map_elements is intentional here: the distributed masking algorithm
        # is stateful per character position and cannot be vectorized with Polars expressions
        # This has a performance cost on large datasets compared to structure_aware,
        # which uses native Polars vectorized operations.
        return col.cast(pl.Utf8).map_elements(self.apply, return_dtype=pl.Utf8)