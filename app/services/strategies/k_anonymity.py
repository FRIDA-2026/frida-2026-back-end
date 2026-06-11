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
            "Mondrian multidimensional k-anonymity. Recursively partitions "
            "the dataset into equivalence classes each containing at least k "
            "records, choosing at each step the QI column with the largest "
            "normalised span. Numerical columns are generalised to ranges; "
            "categorical columns are generalised to pipe-separated value sets."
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

    def apply_dataframe(self, df: pl.DataFrame, columns: list[str]) -> pl.DataFrame:
        missing = [c for c in columns if c not in df.columns]
        if missing:
            raise ValueError(
                f"k-Anonymity: columns not found in DataFrame: {missing}"
            )

        NUMERIC_DTYPES = (
            pl.Int8, pl.Int16, pl.Int32, pl.Int64,
            pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64,
            pl.Float32, pl.Float64, pl.Decimal,
        )

        def _is_numeric(col: str) -> bool:
            if df[col].dtype in NUMERIC_DTYPES:
                return True
            if df[col].dtype in (pl.Utf8, pl.String):
                try:
                    df[col].drop_nulls().cast(pl.Float64)
                    return True
                except Exception:
                    return False
            return False

        num_cols = [c for c in columns if _is_numeric(c)]
        cat_cols = [c for c in columns if c not in num_cols]

        casts = [pl.col(c).cast(pl.Float64) for c in num_cols] + [
            pl.col(c).cast(pl.Utf8) for c in cat_cols
        ]
        df = df.with_columns(casts)
        df = df.with_row_index("__row_idx__")

        global_stats = self._compute_global_stats(df, columns, num_cols)

        partitions = self._mondrian_partition(df, columns, num_cols, global_stats)

        generalised_parts = [
            self._generalise(part, columns, num_cols) for part in partitions
        ]

        result = pl.concat(generalised_parts, how="diagonal").sort("__row_idx__")
        return result.drop("__row_idx__")

    def _compute_global_stats(
        self,
        df: pl.DataFrame,
        qi_cols: list[str],
        num_cols: list[str],
    ) -> dict:
        """Return per-column global range (numerical) or cardinality (categorical)."""
        stats: dict = {}
        for col in qi_cols:
            if col in num_cols:
                stats[col] = {"min": df[col].min(), "max": df[col].max()}
            else:
                stats[col] = {"n_unique": df[col].n_unique()}
        return stats

    def _mondrian_partition(
        self,
        partition: pl.DataFrame,
        qi_cols: list[str],
        num_cols: list[str],
        global_stats: dict,
    ) -> list[pl.DataFrame]:
        """Recursively split *partition* until no split yields two halves >= k."""
        if len(partition) < 2 * self.k:
            return [partition]

        spans = self._normalised_spans(partition, qi_cols, num_cols, global_stats)
        best_col = max(spans, key=spans.__getitem__)

        if spans[best_col] == 0.0:
            return [partition]

        left, right = self._split(partition, best_col, num_cols)

        if len(left) < self.k or len(right) < self.k:
            return [partition]

        return self._mondrian_partition(
            left, qi_cols, num_cols, global_stats
        ) + self._mondrian_partition(right, qi_cols, num_cols, global_stats)

    def _normalised_spans(
        self,
        partition: pl.DataFrame,
        qi_cols: list[str],
        num_cols: list[str],
        global_stats: dict,
    ) -> dict[str, float]:
        spans: dict[str, float] = {}
        for col in qi_cols:
            if col in num_cols:
                g_min = global_stats[col]["min"]
                g_max = global_stats[col]["max"]
                global_range = (g_max - g_min) if g_max != g_min else 0.0
                if global_range == 0.0:
                    spans[col] = 0.0
                else:
                    local_range = partition[col].max() - partition[col].min()
                    spans[col] = float(local_range) / float(global_range)
            else:
                g_n_unique = max(global_stats[col]["n_unique"], 1)
                spans[col] = partition[col].n_unique() / g_n_unique
        return spans

    def _split(
        self,
        partition: pl.DataFrame,
        col: str,
        num_cols: list[str],
    ) -> tuple[pl.DataFrame, pl.DataFrame]:
        if col in num_cols:
            median = partition[col].median()
            left = partition.filter(pl.col(col) <= median)
            right = partition.filter(pl.col(col) > median)
        else:
            vals = sorted(partition[col].unique().to_list())
            mid = len(vals) // 2
            left = partition.filter(pl.col(col).is_in(vals[:mid]))
            right = partition.filter(pl.col(col).is_in(vals[mid:]))

        return left, right

    def _generalise(
        self,
        partition: pl.DataFrame,
        qi_cols: list[str],
        num_cols: list[str],
    ) -> pl.DataFrame:
        """Replace each QI column in *partition* with its generalised value."""
        exprs = []
        for col in qi_cols:
            if col in num_cols:
                lo = partition[col].min()
                hi = partition[col].max()
                lo_s = _fmt_number(lo)
                hi_s = _fmt_number(hi)
                label = lo_s if lo == hi else f"{lo_s}-{hi_s}"
                exprs.append(pl.lit(label).alias(col))
            else:
                vals = sorted(partition[col].unique().to_list())
                label = vals[0] if len(vals) == 1 else "|".join(str(v) for v in vals)
                exprs.append(pl.lit(label).alias(col))

        return partition.with_columns(exprs)

def _fmt_number(v: float | int) -> str:
    """Format a number dropping unnecessary decimal places."""
    if v is None:
        return "None"
    try:
        if v == int(v):
            return str(int(v))
        return str(round(v, 2))
    except (ValueError, TypeError):
        return str(v)