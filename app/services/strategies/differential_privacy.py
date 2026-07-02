import math
import secrets
import polars as pl
from app.services.strategies.base import DatasetMaskingStrategy, register_strategy
from pydantic import BaseModel, Field

# Cryptographically secure RNG
_rng = secrets.SystemRandom()

NUMERIC_DTYPES = (
    pl.Int8, pl.Int16, pl.Int32, pl.Int64,
    pl.UInt8, pl.UInt16, pl.UInt32, pl.UInt64,
    pl.Float32, pl.Float64, pl.Decimal,
)


class DifferentialPrivacyParams(BaseModel):
    epsilon: float = Field(gt=0)


@register_strategy("differential_privacy")
class DifferentialPrivacyMasking(DatasetMaskingStrategy):
    """
    Differential Privacy via the Laplace Mechanism.

    For each selected column:
      - Numerical columns are perturbed with Laplace noise of scale
        ``sensitivity / epsilon``, where ``sensitivity`` is the column's global
        range (max - min). The noisy value is clipped back to [min, max] and
        rounded to 2 decimals.
      - Categorical columns are perturbed with randomised response: the true
        value is kept with probability ``e^epsilon / (e^epsilon + k - 1)``,
        otherwise a value is drawn uniformly from the other k-1 values.

    A lower epsilon means stronger privacy (more noise / more randomisation).
    """

    params_schema = DifferentialPrivacyParams

    metadata = {
        "display_name": "Differential Privacy (Laplace)",
        "description": (
            "Differential privacy-style perturbation. Numerical columns receive Laplace noise "
            "scaled by (column range) / epsilon; categorical columns are perturbed "
            "via randomised response. Lower epsilon means stronger privacy and more "
            "noise."
        ),
        "type": "dataset",
        "params": [
            {
                "name": "epsilon",
                "type": "float",
                "required": True,
                "description": "Privacy budget. Lower values mean stronger privacy and more noise.",
                "constraints": {"gt": 0},
            },
        ],
    }

    def __init__(self, epsilon: float):
        self.epsilon = epsilon

    def apply_dataframe(self, df: pl.DataFrame, columns: list[str]) -> pl.DataFrame:
        missing = [c for c in columns if c not in df.columns]
        if missing:
            raise ValueError(
                f"Differential Privacy: columns not found in DataFrame: {missing}"
            )

        new_columns = []
        for col in columns:
            series = df[col]
            if self._is_numeric(series):
                new_columns.append(self._laplace_column(series))
            else:
                new_columns.append(self._randomised_response(series))

        return df.with_columns(new_columns)

    def _laplace_column(self, series: pl.Series) -> pl.Series:
        """Perturb a numerical column with Laplace noise, clipped to its range."""
        floats = series.cast(pl.Float64)
        lo = floats.min()
        hi = floats.max()

        # All-null or a single distinct value: no range to perturb over.
        if lo is None or hi is None or hi <= lo:
            return floats

        scale = (hi - lo) / self.epsilon
        noise = pl.Series(
            series.name,
            [self._laplace_noise(scale) for _ in range(series.len())],
            dtype=pl.Float64,
        )
        return (floats + noise).clip(lo, hi).round(2)

    def _randomised_response(self, series: pl.Series) -> pl.Series:
        """Perturb a categorical column with randomised response."""
        vals = [v for v in series.unique().to_list() if v is not None]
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
            if _rng.random() < p_keep:
                new_values.append(orig)
                continue
            # Draw uniformly from the other n-1 values by sampling an index in
            # [0, n-2] and skipping over the true value's index
            true_idx = val_to_idx[orig]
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
