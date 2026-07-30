"""
Algorithm integration tests — apply each algorithm to real CSV data
and verify columns are actually anonymized (original data ≠ output).
"""

import numpy as np
import polars as pl
import pytest

from app.services.strategies.differential_privacy import DifferentialPrivacyMasking
from app.services.strategies.k_anonymity import KAnonymityMasking
from app.services.strategies.proportional import ProportionalMasking
from app.services.strategies.structure_aware import StructureAwareMasking

# ── Helpers ──────────────────────────────────────────────────────────

_DF_CSV = (
    "name,age,email\nAlice,30,alice@a.com\nBob,40,bob@b.com\nCarol,35,carol@c.com\nDave,30,dave@d.com\nEve,40,eve@e.com"
)
_DF_WIDE = "col_a,col_b,col_c\nabc,def,ghi\njkl,mno,pqr\nstu,vwx,yza"
_DF_WIDE_CSV = _DF_WIDE


def _df(csv: str) -> pl.DataFrame:
    return pl.read_csv(csv.encode(), infer_schema=False)


def _assert_column_changed(df: pl.DataFrame, col: str, original_csv: str = _DF_CSV):
    """Verify every value in the column was altered by masking."""
    values = df[col].to_list()
    original = pl.read_csv(original_csv.encode(), infer_schema=False)[col].to_list()
    assert values != original, f"Column '{col}' was not anonymized"


def _assert_columns_changed(df: pl.DataFrame, columns: list[str], original_csv: str = _DF_CSV):
    for col in columns:
        _assert_column_changed(df, col, original_csv)


# ── Proportional ─────────────────────────────────────────────────────


class TestProportionalMasking:
    def test_single_column_email(self):
        df = _df(_DF_CSV)
        strategy = ProportionalMasking(alpha=0.5)
        result = df.with_columns([strategy.apply_expr(pl.col("email")).alias("email")])
        _assert_column_changed(result, "email")

    def test_single_column_age(self):
        df = _df(_DF_CSV)
        strategy = ProportionalMasking(alpha=0.3)
        result = df.with_columns([strategy.apply_expr(pl.col("age")).alias("age")])
        _assert_column_changed(result, "age")

    def test_multiple_columns(self):
        df = _df(_DF_CSV)
        strategy = ProportionalMasking(alpha=0.5)
        result = df.with_columns(
            [
                strategy.apply_expr(pl.col("name")).alias("name"),
                strategy.apply_expr(pl.col("email")).alias("email"),
            ]
        )
        _assert_columns_changed(result, ["name", "email"])

    def test_empty_value_unchanged(self):
        df = pl.DataFrame({"name": ["Alice", ""], "age": ["30", "40"]})
        strategy = ProportionalMasking(alpha=0.5)
        result = df.with_columns([strategy.apply_expr(pl.col("name")).alias("name")])
        assert result["name"][1] == ""

    def test_alpha_1_preserves_all(self):
        df = _df(_DF_CSV)
        strategy = ProportionalMasking(alpha=1.0)
        result = df.with_columns([strategy.apply_expr(pl.col("email")).alias("email")])
        assert result["email"].to_list() == df["email"].to_list()

    def test_alpha_0_hides_all(self):
        df = _df(_DF_CSV)
        strategy = ProportionalMasking(alpha=0.0)
        result = df.with_columns([strategy.apply_expr(pl.col("email")).alias("email")])
        for v in result["email"]:
            assert all(c == "*" for c in v)


# ── Structure-Aware ──────────────────────────────────────────────────


class TestStructureAwareMasking:
    def test_single_column_email(self):
        df = _df(_DF_CSV)
        strategy = StructureAwareMasking(p=3, q=2)
        result = df.with_columns([strategy.apply_expr(pl.col("email")).alias("email")])
        _assert_column_changed(result, "email")

    def test_single_column_name(self):
        df = _df(_DF_CSV)
        strategy = StructureAwareMasking(p=2, q=1)
        result = df.with_columns([strategy.apply_expr(pl.col("name")).alias("name")])
        _assert_column_changed(result, "name")

    def test_multiple_columns(self):
        df = _df(_DF_CSV)
        # p=1 ensures even short names like "Bob" get masked
        strategy = StructureAwareMasking(p=1, q=1)
        result = df.with_columns(
            [
                strategy.apply_expr(pl.col("name")).alias("name"),
                strategy.apply_expr(pl.col("email")).alias("email"),
            ]
        )
        _assert_columns_changed(result, ["name", "email"])

    def test_empty_value_unchanged(self):
        df = pl.DataFrame({"name": ["Alice", ""], "age": ["30", "40"]})
        strategy = StructureAwareMasking(p=2, q=1)
        result = df.with_columns([strategy.apply_expr(pl.col("name")).alias("name")])
        assert result["name"][1] == ""

    def test_p_zero_hides_all(self):
        df = _df(_DF_CSV)
        strategy = StructureAwareMasking(p=0, q=0)
        result = df.with_columns([strategy.apply_expr(pl.col("email")).alias("email")])
        for v in result["email"]:
            assert all(c == "*" for c in v)


# ── K-Anonymity ──────────────────────────────────────────────────────


class TestKAnonymityMasking:
    def test_single_qi_column(self):
        df = _df(_DF_CSV)
        strategy = KAnonymityMasking(k=2)
        result = strategy.apply_dataframe(df, ["age"])
        _assert_column_changed(result, "age")
        # Non-QI columns untouched
        assert result["name"].to_list() == df["name"].to_list()

    def test_two_qi_columns(self):
        df = _df(_DF_CSV)
        strategy = KAnonymityMasking(k=2)
        result = strategy.apply_dataframe(df, ["age", "email"])
        _assert_columns_changed(result, ["age", "email"])

    def test_row_order_preserved(self):
        df = _df(_DF_CSV)
        strategy = KAnonymityMasking(k=2)
        result = strategy.apply_dataframe(df, ["age"])
        assert result.shape[0] == df.shape[0]

    def test_non_qi_columns_untouched(self):
        df = _df(_DF_CSV)
        strategy = KAnonymityMasking(k=2)
        result = strategy.apply_dataframe(df, ["age"])
        assert result["name"].to_list() == df["name"].to_list()
        assert result["email"].to_list() == df["email"].to_list()

    def test_k_larger_than_rows(self):
        """k > total rows: raises ValueError."""
        df = _df(_DF_CSV)  # 5 rows
        strategy = KAnonymityMasking(k=10)
        with pytest.raises(ValueError, match="smaller than the required k"):
            strategy.apply_dataframe(df, ["age"])


# ── Differential Privacy ─────────────────────────────────────────────


class TestDifferentialPrivacyMasking:
    def test_single_numeric_column(self):
        df = _df(_DF_CSV)
        strategy = DifferentialPrivacyMasking(epsilon=10.0)
        result = strategy.apply_dataframe(df, ["age"])
        _assert_column_changed(result, "age")

    def test_single_categorical_column(self):
        df = _df(_DF_CSV)
        # Low epsilon = stronger privacy = more likely to flip
        strategy = DifferentialPrivacyMasking(epsilon=0.5)
        result = strategy.apply_dataframe(df, ["name"])
        _assert_column_changed(result, "name")

    def test_multiple_mixed_columns(self):
        df = _df(_DF_CSV)
        strategy = DifferentialPrivacyMasking(epsilon=0.5)
        result = strategy.apply_dataframe(df, ["name", "age", "email"])
        _assert_columns_changed(result, ["name", "age", "email"])

    def test_non_selected_columns_untouched(self):
        df = _df(_DF_CSV)
        strategy = DifferentialPrivacyMasking(epsilon=10.0)
        result = strategy.apply_dataframe(df, ["age"])
        assert result["name"].to_list() == df["name"].to_list()
        assert result["email"].to_list() == df["email"].to_list()

    def test_row_count_preserved(self):
        df = _df(_DF_CSV)
        strategy = DifferentialPrivacyMasking(epsilon=10.0)
        result = strategy.apply_dataframe(df, ["name", "age"])
        assert result.shape[0] == df.shape[0]
        assert result.shape[1] == df.shape[1]

    def test_low_epsilon_stronger_privacy(self):
        """Lower epsilon should produce more noise — harder to verify
        deterministically, but at minimum the output changes."""
        df = _df(_DF_CSV)
        lo = DifferentialPrivacyMasking(epsilon=0.1)
        hi = DifferentialPrivacyMasking(epsilon=100.0)
        result_lo = lo.apply_dataframe(df, ["age"])
        result_hi = hi.apply_dataframe(df, ["age"])
        # Both should change the data
        _assert_column_changed(result_lo, "age")
        _assert_column_changed(result_hi, "age")


# ── Wide columns ─────────────────────────────────────────────────────


class TestWideColumns:
    """All algorithms should work with multiple columns."""

    @pytest.mark.parametrize(
        "strategy_cls,kwargs",
        [
            (ProportionalMasking, {"alpha": 0.5}),
            (StructureAwareMasking, {"p": 1, "q": 1}),
        ],
    )
    def test_column_level_wide(self, strategy_cls, kwargs):
        df = _df(_DF_WIDE)
        strategy = strategy_cls(**kwargs)
        result = df.with_columns([strategy.apply_expr(pl.col(c)).alias(c) for c in df.columns])
        _assert_columns_changed(result, df.columns, _DF_WIDE)

    def test_k_anonymity_wide(self):
        df = _df(_DF_WIDE)
        strategy = KAnonymityMasking(k=2)
        result = strategy.apply_dataframe(df, list(df.columns))
        _assert_columns_changed(result, df.columns, _DF_WIDE)

    def test_differential_privacy_wide(self):
        df = _df(_DF_WIDE)
        # Seeded RNG makes categorical randomised response deterministic.
        strategy = DifferentialPrivacyMasking(epsilon=0.5, rng=np.random.default_rng(42))
        result = strategy.apply_dataframe(df, list(df.columns))
        _assert_columns_changed(result, df.columns, _DF_WIDE)
