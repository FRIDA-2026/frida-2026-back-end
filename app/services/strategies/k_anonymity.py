import polars as pl
from app.services.strategies.base import DatasetMaskingStrategy, register_strategy
from pydantic import BaseModel, Field


class KAnonymityParams(BaseModel):
    k: int = Field(ge=2)

@register_strategy("k_anonymity")
class KAnonymityMasking(DatasetMaskingStrategy):
    params_schema = KAnonymityParams

    metadata = {
        "display_name": "k-Anonymity",
        "description": (
            "Guarantees that every combination of quasi-identifier values "
            "appears in at least k rows. Rarer combinations have all their "
            "quasi-identifier columns suppressed."
        ),
        "type": "dataset",
        "params": [
            {
                "name": "k",
                "type": "int",
                "required": True,
                "description": "Minimum rows that must share the same QI combination",
                "constraints": {"ge": 2},
            },
        ],
    }

    def __init__(self, k: int):
        self.k = k
        self.suppression_value = "*****"

    def apply_dataframe(self, df: pl.DataFrame, columns: list[str]) -> pl.DataFrame:

        missing = [c for c in columns if c not in df.columns]
        if missing:
            raise ValueError(f"k-Anonymity: columns not found in DataFrame: {missing}")

        df = df.with_columns([pl.col(c).cast(pl.Utf8) for c in columns])

        df = df.with_columns(
            pl.len().over(columns).alias("__qi_freq__")
        )

        df = df.with_columns([
            pl.when(pl.col("__qi_freq__") >= self.k)
            .then(pl.col(c))
            .otherwise(pl.lit(self.suppression_value))
            .alias(c)
            for c in columns
        ])

        return df.drop("__qi_freq__")