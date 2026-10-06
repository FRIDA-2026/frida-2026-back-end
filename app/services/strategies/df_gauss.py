import math
import os

import numpy as np
import polars as pl
from pydantic import BaseModel, Field, field_validator

from app.core.exceptions import HighCardinalityColumnException
from app.schemas.anonymization import EPSILON_MIN
from app.services.strategies.base import StreamableDatasetMaskingStrategy, register_strategy

NUMERIC_DTYPES = (
    pl.Int8,
    pl.Int16,
    pl.Int32,
    pl.Int64,
    pl.UInt8,
    pl.UInt16,
    pl.UInt32,
    pl.UInt64,
    pl.Float32,
    pl.Float64,
    pl.Decimal,
)

MAX_CATEGORICAL_CARDINALITY = 10_000


class _ColumnStat:
    """Mutable per-column accumulator folded over batches in the streaming stats pass."""

    __slots__ = ("capped", "distinct", "hi", "lo", "non_numeric", "saw_numeric")

    def __init__(self):
        self.saw_numeric = False
        self.non_numeric = False
        self.lo = None
        self.hi = None
        self.distinct: set = set()
        self.capped = False

    def is_numeric(self) -> bool:
        return self.saw_numeric and not self.non_numeric


class DFGaussParams(BaseModel):
    epsilon: float = Field(ge=EPSILON_MIN, lt=1.0)
    delta: float = Field(default=1e-5, gt=0, lt=1)
    bounds: dict[str, tuple[float, float]] | None = None

    @field_validator("bounds")
    @classmethod
    def _validate_bounds(cls, v):
        if v:
            for col, (lo, hi) in v.items():
                if hi <= lo:
                    raise ValueError(f"bounds for column '{col}' must have lower < upper, got [{lo}, {hi}]")
        return v


@register_strategy("df_gauss")
class DFGaussMasking(StreamableDatasetMaskingStrategy):
    """
    Gaussian Differential Privacy Mechanism.

    Numerical QIs: perturbed with N(0, sigma^2) noise, where
    sigma = sensitivity * sqrt(2 * ln(1.25 / delta)) / epsilon.

    Categorical QIs: same randomised response as Laplace.
    """

    params_schema = DFGaussParams

    metadata = {
        "display_name": "Differential Privacy (Gaussian)",
        "description": (
            "Gaussian differential privacy-style perturbation. Numerical columns receive Gaussian noise "
            "based on the sensitivity, epsilon, and delta; categorical columns are perturbed via randomised "
            "response. "
            "Note: The privacy budget (epsilon and delta) is applied independently per column (composed privacy loss). "
            "If public bounds are omitted, the numerical min/max and the categorical distinct values are inferred "
            "from the private dataset, acting as data-dependent heuristics without a formal DP guarantee."
        ),
        "type": "dataset",
        "params": [
            {
                "name": "epsilon",
                "type": "float",
                "required": True,
                "description": (
                    f"Privacy budget from {EPSILON_MIN:g} up to (but not including) 1.0. "
                    "Lower values mean stronger privacy and more noise."
                ),
                "constraints": {"ge": EPSILON_MIN, "lt": 1.0},
            },
            {
                "name": "delta",
                "type": "float",
                "required": False,
                "description": "Probability of information accidentally leaking (default 1e-5; e.g., 1e-5).",
                "constraints": {"gt": 0, "lt": 1},
            },
            {
                "name": "bounds",
                "type": "object",
                "required": False,
                "description": "Optional public, data-independent bounds per numeric column.",
            },
        ],
    }

    def __init__(
        self,
        epsilon: float,
        delta: float = 1e-5,
        bounds: dict[str, tuple[float, float]] | None = None,
        rng: np.random.Generator | None = None,
    ):
        self.epsilon = epsilon
        self.delta = delta
        self.bounds = bounds
        self._rng = rng if rng is not None else self._default_rng()

    @staticmethod
    def _default_rng() -> np.random.Generator | None:
        # None routes _uniforms through the cryptographically secure os.urandom
        # path. Tests monkeypatch this to return a seeded Generator.
        return None

    def _uniforms(self, size: int) -> np.ndarray:
        """
        ``size`` uniform floats in [0, 1). Drawn from the OS CSPRNG by default
        (cryptographically secure, required for a sound DP guarantee).
        """
        if self._rng is not None:
            return self._rng.random(size)

        ints = np.frombuffer(os.urandom(8 * size), dtype=np.uint64)
        return (ints >> 11) * (1.0 / 2**53)

    def _gaussian_noise(self, sigma: float, size: int) -> np.ndarray:
        """Gera ruído Gaussiano usando a Transformada de Box-Muller com CSPRNG."""
        u1 = self._uniforms(size)
        u2 = self._uniforms(size)

        u1 = np.maximum(u1, np.finfo(float).eps)

        z0 = np.sqrt(-2.0 * np.log(u1)) * np.cos(2.0 * np.pi * u2)
        return sigma * z0

    def apply_dataframe(self, df: pl.DataFrame, columns: list[str]) -> pl.DataFrame:
        missing = [c for c in columns if c not in df.columns]
        if missing:
            raise ValueError(f"Gaussian DP: columns not found in DataFrame: {missing}")

        stats = {col: self._stats_from_series(df[col]) for col in columns}
        return self.apply_with_stats(df, columns, stats)

    def _stats_from_series(self, series: pl.Series) -> dict:
        if self._is_numeric(series):
            floats = series.cast(pl.Float64)
            return {"numeric": True, "lo": floats.min(), "hi": floats.max()}
        vals = [v for v in series.unique().to_list() if v is not None]
        if len(vals) > MAX_CATEGORICAL_CARDINALITY:
            raise HighCardinalityColumnException(series.name, MAX_CATEGORICAL_CARDINALITY)
        return {"numeric": False, "vals": vals}

    def new_stats_accumulator(self, columns: list[str]) -> dict:
        return {col: _ColumnStat() for col in columns}

    def update_stats(self, accumulator: dict, df: pl.DataFrame, columns: list[str]) -> None:
        for col in columns:
            stat = accumulator[col]
            non_null = df[col].drop_nulls()
            if non_null.len() == 0:
                continue

            try:
                floats = non_null.cast(pl.Float64, strict=True)
            except Exception:
                stat.non_numeric = True
            else:
                stat.saw_numeric = True
                bmin, bmax = floats.min(), floats.max()
                if bmin is not None:
                    stat.lo = bmin if stat.lo is None else min(stat.lo, bmin)
                    stat.hi = bmax if stat.hi is None else max(stat.hi, bmax)

            if not stat.capped:
                for v in non_null.unique().to_list():
                    stat.distinct.add(v)
                    if len(stat.distinct) > MAX_CATEGORICAL_CARDINALITY:
                        stat.capped = True
                        break

    def finalize_stats(self, accumulator: dict) -> dict:
        stats = {}
        for col, stat in accumulator.items():
            if stat.is_numeric():
                stats[col] = {"numeric": True, "lo": stat.lo, "hi": stat.hi}
            elif stat.capped:
                raise HighCardinalityColumnException(col, MAX_CATEGORICAL_CARDINALITY)
            else:
                stats[col] = {"numeric": False, "vals": list(stat.distinct)}
        return stats

    def apply_with_stats(self, df: pl.DataFrame, columns: list[str], stats: dict) -> pl.DataFrame:
        new_columns = []
        for col in columns:
            series = df[col]
            stat = stats[col]
            if stat["numeric"]:
                new_columns.append(self._gaussian_column(series, stat["lo"], stat["hi"]))
            else:
                new_columns.append(self._randomised_response(series, stat["vals"]))

        return df.with_columns(new_columns)

    def _gaussian_column(self, series: pl.Series, lo, hi) -> pl.Series:
        """
        Perturb a numerical column with Gaussian noise, clamped to ``[lo, hi]``.

        Note on bounds: If public bounds are supplied, they override the empirical min/max.
        Columns with empirical cardinality < 2 are skipped, *unless* public bounds are
        provided. 
        
        Known DP gap: If no public bounds are provided and the column is empirically constant
        (hi <= lo), it is returned completely unperturbed (zero noise, zero privacy).
        """
        floats = series.cast(pl.Float64)

        bound = self.bounds.get(series.name) if self.bounds else None
        if bound is not None:
            lo, hi = bound

        if lo is None or hi is None or hi <= lo:
            return series

        clamped = floats.clip(lo, hi)
        sensitivity = hi - lo
        sigma = sensitivity * math.sqrt(2.0 * math.log(1.25 / self.delta)) / self.epsilon

        noise_vals = self._gaussian_noise(sigma, series.len())
        noise = pl.Series(series.name, noise_vals, dtype=pl.Float64)

        result = (clamped + noise).clip(lo, hi)

        if series.dtype in (pl.Int8, pl.Int16, pl.Int32, pl.Int64, pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64):
            lo_int = round(lo)
            hi_int = round(hi)
            if hi_int <= lo_int:
                return pl.Series(series.name, [lo_int] * series.len(), dtype=series.dtype)
            return result.round(0).cast(series.dtype).clip(lo_int, hi_int)

        rounded = result.round(2)
        return rounded.cast(pl.Float32) if series.dtype == pl.Float32 else rounded

    def _randomised_response(self, series: pl.Series, vals: list) -> pl.Series:
        """Perturb a categorical column with randomised response over ``vals``."""
        n = len(vals)
        if n < 2:
            return series

        e_eps = math.exp(self.epsilon)
        p_keep = e_eps / (e_eps + n - 1)
        val_to_idx = {v: i for i, v in enumerate(vals)}
        values = series.to_list()

        true_idx = np.array([val_to_idx.get(v, -1) for v in values], dtype=np.int64)
        m = true_idx.shape[0]

        keep = self._uniforms(m) < p_keep
        drawn = np.floor(self._uniforms(m) * (n - 1)).astype(np.int64)
        shifted = np.where(drawn < true_idx, drawn, drawn + 1)

        replace = (~keep) & (true_idx >= 0)
        final_idx = np.where(replace, shifted, true_idx)

        lookup = np.array(vals, dtype=object)
        orig = np.array(values, dtype=object)
        out = np.where(final_idx < 0, orig, lookup[final_idx])
        return pl.Series(series.name, out.tolist(), dtype=series.dtype)

    @staticmethod
    def _is_numeric(series: pl.Series) -> bool:
        if series.dtype in NUMERIC_DTYPES:
            return True
        if series.dtype in (pl.Utf8, pl.String):
            non_null = series.drop_nulls()
            if len(non_null) == 0:
                return False
            try:
                non_null.cast(pl.Float64)
                return True
            except Exception:
                return False
        return False