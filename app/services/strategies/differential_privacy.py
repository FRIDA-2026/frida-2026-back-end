import math
import secrets
import polars as pl
from pydantic import BaseModel, Field, field_validator

from app.services.strategies.base import StreamableDatasetMaskingStrategy, register_strategy

EPSILON_MAX = 20.0

# Cryptographically secure RNG
_rng = secrets.SystemRandom()

NUMERIC_DTYPES = (
    pl.Int8, pl.Int16, pl.Int32, pl.Int64,
    pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64,
    pl.Float32, pl.Float64, pl.Decimal,
)


MAX_STREAM_CARDINALITY = 10_000


class _ColumnStat:
    """Mutable per-column accumulator folded over batches in the streaming stats pass."""

    __slots__ = ("saw_numeric", "non_numeric", "lo", "hi", "distinct", "capped")

    def __init__(self):
        self.saw_numeric = False  # at least one non-null value parsed as a number
        self.non_numeric = False  # at least one non-null value did not parse
        self.lo = None
        self.hi = None
        self.distinct: set = set()
        self.capped = False       # distinct set exceeded MAX_STREAM_CARDINALITY

    def is_numeric(self) -> bool:
        # Numeric iff every non-null value seen parsed as a number. Mirrors the
        # eager _is_numeric decision (all-or-nothing over the whole column).
        return self.saw_numeric and not self.non_numeric


class DifferentialPrivacyParams(BaseModel):
    epsilon: float = Field(gt=0, le=EPSILON_MAX)
    # Optional public, data-independent bounds per numeric column
    bounds: dict[str, tuple[float, float]] | None = None

    @field_validator("bounds")
    @classmethod
    def _validate_bounds(cls, v):
        if v:
            for col, (lo, hi) in v.items():
                if hi <= lo:
                    raise ValueError(
                        f"bounds for column '{col}' must have lower < upper, got [{lo}, {hi}]"
                    )
        return v


@register_strategy("differential_privacy")
class DifferentialPrivacyMasking(StreamableDatasetMaskingStrategy):
    """
    Differential Privacy-style perturbation: the Laplace Mechanism for numeric
    columns and Randomised Response for categorical columns.

    For each selected column:
      - Numerical columns are perturbed with Laplace noise of scale
        ``(hi - lo) / epsilon``. The bounds ``[lo, hi]`` come from the per-column
        ``bounds`` argument when provided, and otherwise fall back to the
        column's observed min/max. Values are clamped to ``[lo, hi]`` before and
        after adding noise, and rounded to 2 decimals.
      - Categorical columns are perturbed with randomised response over the
        observed set of distinct values: the true value is kept with probability
        ``e^epsilon / (e^epsilon + k - 1)``, otherwise a value is drawn uniformly
        from the other k-1 values.

    A lower epsilon means stronger privacy (more noise / more randomisation).
    """

    params_schema = DifferentialPrivacyParams

    metadata = {
        "display_name": "Differential Privacy (Laplace)",
        "description": (
            "Differential privacy-style perturbation. Numerical columns receive Laplace noise "
            "scaled by (range) / epsilon; categorical columns are perturbed via randomised "
            "response. Lower epsilon means stronger privacy and more noise. Provide public "
            "per-column bounds for a data-independent sensitivity; otherwise the observed "
            "min/max is used as a heuristic fallback without a formal DP guarantee."
        ),
        "type": "dataset",
        "params": [
            {
                "name": "epsilon",
                "type": "float",
                "required": True,
                "description": "Privacy budget. Lower values mean stronger privacy and more noise.",
                "constraints": {"gt": 0, "le": EPSILON_MAX},
            },
            {
                "name": "bounds",
                "type": "object",
                "required": False,
                "description": (
                    "Optional public, data-independent bounds per numeric column, as "
                    "{\"column\": [lower, upper]}. When provided, the Laplace sensitivity uses "
                    "these bounds (a proper DP mechanism). When omitted, sensitivity falls back "
                    "to the column's observed min/max, which is data-dependent and carries no "
                    "formal DP guarantee."
                ),
            },
        ],
    }

    def __init__(self, epsilon: float, bounds: dict[str, tuple[float, float]] | None = None):
        self.epsilon = epsilon
        self.bounds = bounds

    def apply_dataframe(self, df: pl.DataFrame, columns: list[str]) -> pl.DataFrame:
        missing = [c for c in columns if c not in df.columns]
        if missing:
            raise ValueError(
                f"Differential Privacy: columns not found in DataFrame: {missing}"
            )

        stats = {col: self._stats_from_series(df[col]) for col in columns}
        return self.apply_with_stats(df, columns, stats)

    def _stats_from_series(self, series: pl.Series) -> dict:
        """Global stats for one column, computed from a full in-memory series."""
        if self._is_numeric(series):
            floats = series.cast(pl.Float64)
            return {"numeric": True, "lo": floats.min(), "hi": floats.max()}
        vals = [v for v in series.unique().to_list() if v is not None]
        return {"numeric": False, "vals": vals}

    # Two-pass processing for large files

    def new_stats_accumulator(self, columns: list[str]) -> dict:
        return {col: _ColumnStat() for col in columns}

    def update_stats(self, accumulator: dict, df: pl.DataFrame, columns: list[str]) -> None:
        """Fold one all-Utf8 batch DataFrame into the running per-column stats."""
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

            # Track the categorical domain in case the column turns out non-numeric.
            if not stat.capped:
                for v in non_null.unique().to_list():
                    stat.distinct.add(v)
                    if len(stat.distinct) > MAX_STREAM_CARDINALITY:
                        stat.capped = True
                        break

    def finalize_stats(self, accumulator: dict) -> dict:
        stats = {}
        for col, stat in accumulator.items():
            if stat.is_numeric():
                stats[col] = {"numeric": True, "lo": stat.lo, "hi": stat.hi}
            elif stat.capped:
                # Too many distinct categories for randomised response to be
                # meaningful: leave the column untouched.
                stats[col] = {"numeric": False, "passthrough": True}
            else:
                stats[col] = {"numeric": False, "vals": list(stat.distinct)}
        return stats

    def apply_with_stats(self, df: pl.DataFrame, columns: list[str], stats: dict) -> pl.DataFrame:
        """Perturb the given columns of a DataFrame using precomputed global stats."""
        new_columns = []
        for col in columns:
            series = df[col]
            stat = stats[col]
            if stat["numeric"]:
                new_columns.append(self._laplace_column(series, stat["lo"], stat["hi"]))
            elif stat.get("passthrough"):
                new_columns.append(series)
            else:
                new_columns.append(self._randomised_response(series, stat["vals"]))

        return df.with_columns(new_columns)

    def _laplace_column(self, series: pl.Series, lo, hi) -> pl.Series:
        """
        Perturb a numerical column with Laplace noise, clamped to ``[lo, hi]``.

        The bounds ``[lo, hi]`` come from the stats pass (the column's observed
        min/max), but public per-column ``bounds`` override them when supplied.
        The observed min/max is a data-dependent heuristic without a formal DP
        guarantee.
        """
        floats = series.cast(pl.Float64)

        bound = self.bounds.get(series.name) if self.bounds else None
        if bound is not None:
            lo, hi = bound

        # All-null or a single distinct value: no range to perturb over.
        if lo is None or hi is None or hi <= lo:
            return floats

        clamped = floats.clip(lo, hi)

        scale = (hi - lo) / self.epsilon
        noise = pl.Series(
            series.name,
            [self._laplace_noise(scale) for _ in range(series.len())],
            dtype=pl.Float64,
        )
        return (clamped + noise).clip(lo, hi).round(2)

    def _randomised_response(self, series: pl.Series, vals: list) -> pl.Series:
        """Perturb a categorical column with randomised response over ``vals``."""
        n = len(vals)
        if n < 2:
            return series

        e_eps = math.exp(self.epsilon)
        p_keep = e_eps / (e_eps + n - 1)
        val_to_idx = {v: i for i, v in enumerate(vals)}

        new_values = []
        for orig in series.to_list():
            if orig is None:
                new_values.append(None)
                continue
            true_idx = val_to_idx.get(orig)
            if true_idx is None or _rng.random() < p_keep:
                new_values.append(orig)
                continue
            # Draw uniformly from the other n-1 values by sampling an index in
            # [0, n-2] and skipping over the true value's index
            drawn = _rng.randrange(n - 1)
            shifted = drawn if drawn < true_idx else drawn + 1
            new_values.append(vals[shifted])

        return pl.Series(series.name, new_values, dtype=series.dtype)

    @staticmethod
    def _laplace_noise(scale: float) -> float:
        """
        Draws a sample from a Laplace(0, scale) distribution.

        Built as the difference of two i.i.d. exponential variates with mean
        ``scale``, which is exactly Laplace(0, scale). This avoids the infinities
        that inverse-CDF sampling can hit at the distribution tails.
        """
        rate = 1.0 / scale
        return _rng.expovariate(rate) - _rng.expovariate(rate)

    @staticmethod
    def _is_numeric(series: pl.Series) -> bool:
        """True if the column is numeric, or string values parseable as numbers."""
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
