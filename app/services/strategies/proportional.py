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
        alpha = self.alpha
        floor = math.floor
        
        _mask_cache: dict[int, list[bool]] = {}

        def _get_mask(n: int) -> list[bool]:
            if n not in _mask_cache:
                _mask_cache[n] = [
                    floor((i+1) * alpha) > floor(i * alpha)
                    for i in range(n)
                ]
            return _mask_cache[n]

        def _batch(s: pl.Series) -> pl.Series:
            results = []
            for v in s:
                if not v:
                    results.append(v)
                    continue
                mask = _get_mask(len(v))
                results.append("".join(c if m else "*" for c, m in zip(v, mask)))
            return pl.Series(results, dtype=pl.Utf8)

        return col.cast(pl.Utf8).map_batches(_batch, return_dtype=pl.Utf8)