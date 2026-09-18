import glob
import os
import uuid
from unittest.mock import patch

import numpy as np
import polars as pl
import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from pydantic import ValidationError

from app.core.config import settings
from app.core.encryption import encrypt_chunk
from app.schemas.anonymization import EPSILON_MAX, EPSILON_MIN, DifferentialPrivacyRequest, MaskingConfig
from app.services.formats.base import Format
from app.services.strategies.base import MaskingRegistry
from app.services.strategies.differential_privacy import (
    DifferentialPrivacyMasking,
    DifferentialPrivacyParams,
)
from app.services.timing import JobTiming
from app.tasks.dataset import _apply_dataset_streaming, _apply_masking_eager


@pytest.fixture(autouse=True)
def cleanup_generated_files():
    before = set(glob.glob(str(settings.TEMP_DIR / "*")))
    before |= set(glob.glob(str(settings.PROCESSED_DIR / "*")))
    yield
    after = set(glob.glob(str(settings.TEMP_DIR / "*")))
    after |= set(glob.glob(str(settings.PROCESSED_DIR / "*")))
    for f in after - before:
        try:
            if os.path.isfile(f):
                os.remove(f)
        except Exception:
            pass


@pytest.fixture(autouse=True)
def seeded_random(monkeypatch):
    """
    Make the DP mechanisms deterministic per test by injecting a seeded RNG.

    Production draws noise from the OS CSPRNG (os.urandom), which can't be
    seeded, so tests override the strategy's default RNG with a seeded numpy
    Generator instead.
    """
    monkeypatch.setattr(
        DifferentialPrivacyMasking,
        "_default_rng",
        staticmethod(lambda: np.random.default_rng(12345)),
    )
    yield


def _df_str(data: dict) -> pl.DataFrame:
    """DataFrame with all columns as Utf8 (simulates a CSV read as text)."""
    return pl.DataFrame(data).with_columns(pl.all().cast(pl.Utf8))


def _df_num(data: dict) -> pl.DataFrame:
    """DataFrame with native numeric values."""
    return pl.DataFrame(data)


class TestDifferentialPrivacyNumeric:
    def test_noisy_values_stay_within_column_range(self):
        """Laplace noise must be clipped back into the original [min, max]."""
        df = _df_num({"salary": [1000, 2000, 3000, 4000, 5000]})
        result = DifferentialPrivacyMasking(epsilon=0.5).apply_dataframe(df, ["salary"])
        out = result["salary"].to_list()
        assert all(1000 <= v <= 5000 for v in out)

    def test_numeric_output_respects_original_dtype(self):
        """Perturbed numeric columns keep their original dtype (int stays int, float stays float)."""
        df = _df_num({"age": [20, 30, 40, 50], "score": [1.5, 2.5, 3.5, 4.5]})
        result = DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["age", "score"])
        assert result["age"].dtype == pl.Int64
        assert result["score"].dtype == pl.Float64

    def test_integer_output_is_whole_numbers(self):
        """Integer columns are rounded to whole numbers after perturbation, not decimals."""
        df = _df_num({"age": [20, 30, 40, 50]})
        result = DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["age"])
        for v in result["age"].to_list():
            assert isinstance(v, int), f"Expected int, got {type(v).__name__}: {v}"

    def test_numeric_values_rounded_to_two_decimals(self):
        """Noisy numeric values are rounded to 2 decimal places."""
        df = _df_num({"score": [10.0, 20.0, 30.0, 40.0, 50.0]})
        result = DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["score"])
        for v in result["score"].to_list():
            assert round(v, 2) == v

    def test_single_distinct_value_unchanged(self):
        """A column with no range (hi <= lo) cannot be perturbed and is left as-is."""
        df = _df_num({"const": [42, 42, 42, 42]})
        result = DifferentialPrivacyMasking(epsilon=0.1).apply_dataframe(df, ["const"])
        assert result["const"].to_list() == [42.0, 42.0, 42.0, 42.0]

    def test_all_null_numeric_unchanged(self):
        """An all-null numeric column has no min/max and is returned unchanged."""
        df = pl.DataFrame({"age": [None, None, None]}, schema={"age": pl.Float64})
        result = DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["age"])
        assert result["age"].to_list() == [None, None, None]

    def test_numeric_string_column_treated_as_numeric(self):
        """A Utf8 column whose values parse as numbers is perturbed numerically."""
        df = _df_str({"age": ["20", "30", "40", "50"]})
        result = DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["age"])
        out = result["age"].to_list()
        assert all(20.0 <= v <= 50.0 for v in out)

    def test_lower_epsilon_adds_more_noise(self):
        """Stronger privacy (smaller epsilon) should perturb values more on average."""
        values = list(range(0, 1000))
        df = _df_num({"x": values})

        # Same seeded uniforms for both, so only epsilon (the noise scale) differs.
        low_priv = DifferentialPrivacyMasking(epsilon=5.0, rng=np.random.default_rng(7)).apply_dataframe(df, ["x"])
        high_priv = DifferentialPrivacyMasking(epsilon=0.1, rng=np.random.default_rng(7)).apply_dataframe(df, ["x"])

        orig = df["x"].cast(pl.Float64)
        dist_low = (low_priv["x"] - orig).abs().mean()
        dist_high = (high_priv["x"] - orig).abs().mean()
        assert dist_high > dist_low

    def test_explicit_bounds_clamp_output(self):
        """
        Public per-column bounds define the clamp range (data-independent),
        regardless of the column's actual min/max.
        """
        df = _df_num({"x": [0.0, 25.0, 50.0, 75.0, 100.0]})
        result = DifferentialPrivacyMasking(epsilon=2.0, bounds={"x": (40.0, 60.0)}).apply_dataframe(df, ["x"])
        out = result["x"].to_list()
        assert all(40.0 <= v <= 60.0 for v in out)

    def test_explicit_bounds_ignore_observed_range(self):
        """
        With bounds wider than the data, the sensitivity/scale comes from the
        public bounds — so noisy values can leave the observed [min, max].
        """
        df = _df_num({"x": [50.0] * 200})
        result = DifferentialPrivacyMasking(epsilon=0.5, bounds={"x": (0.0, 100.0)}).apply_dataframe(df, ["x"])
        out = result["x"].to_list()
        # A constant column would be untouched under the min/max fallback (no
        # range). With explicit bounds it gets real Laplace noise instead.
        assert any(v != 50.0 for v in out)
        assert all(0.0 <= v <= 100.0 for v in out)


class TestDifferentialPrivacySecureRandomness:
    """The production path must draw noise from the OS CSPRNG, not a PRNG."""

    def test_os_urandom_path_perturbs_within_range(self):
        """Force the secure branch (rng=None) and confirm it produces valid noise."""
        strategy = DifferentialPrivacyMasking(epsilon=1.0)
        strategy._rng = None  # bypass the seeded test RNG -> real os.urandom
        df = _df_num({"age": [10, 20, 30, 40, 50, 60, 70, 80]})
        out = strategy.apply_dataframe(df, ["age"])["age"].to_list()
        assert len(out) == 8
        assert all(10 <= v <= 80 for v in out)
        # os.urandom is non-deterministic: values should actually be perturbed.
        assert any(v not in (10, 20, 30, 40, 50, 60, 70, 80) for v in out)


class TestDifferentialPrivacyCategorical:
    def test_output_values_drawn_from_original_domain(self):
        """Randomised response can only emit values already present in the column."""
        df = _df_str({"city": ["SP", "RJ", "BH", "SP", "RJ", "BH"] * 5})
        result = DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["city"])
        domain = {"SP", "RJ", "BH"}
        assert set(result["city"].to_list()) <= domain

    def test_single_unique_value_unchanged(self):
        """A categorical column with <2 distinct values has nothing to randomise."""
        df = _df_str({"city": ["SP", "SP", "SP"]})
        result = DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["city"])
        assert result["city"].to_list() == ["SP", "SP", "SP"]

    def test_high_epsilon_keeps_most_values(self):
        """With a very large epsilon, randomised response keeps the true value with high probability."""
        cities = ["SP", "RJ", "BH", "POA", "REC"] * 200
        df = _df_str({"city": cities})
        result = DifferentialPrivacyMasking(epsilon=20.0).apply_dataframe(df, ["city"])
        kept = sum(a == b for a, b in zip(cities, result["city"].to_list(), strict=False))
        assert kept / len(cities) > 0.9

    def test_categorical_dtype_preserved(self):
        """Randomised response keeps the original column dtype."""
        df = _df_str({"city": ["SP", "RJ", "BH", "SP"]})
        result = DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["city"])
        assert result["city"].dtype == df["city"].dtype


class TestDifferentialPrivacyDataFrame:
    def test_raises_on_missing_column(self):
        df = _df_num({"age": [20, 30]})
        with pytest.raises(ValueError, match="columns not found"):
            DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["age", "nonexistent"])

    def test_high_cardinality_categorical_fails_closed_eager(self):
        """
        The in-memory path must also fail on an over-cardinality categorical
        column, so behaviour doesn't depend on file size.
        """
        from app.core.exceptions import HighCardinalityColumnException

        strategy = DifferentialPrivacyMasking(epsilon=1.0)
        df = _df_str({"id": ["a", "b", "c", "d", "e"]})
        with (
            patch("app.services.strategies.differential_privacy.MAX_CATEGORICAL_CARDINALITY", 3),
            pytest.raises(HighCardinalityColumnException),
        ):
            strategy.apply_dataframe(df, ["id"])

    def test_row_count_preserved(self):
        df = _df_num({"age": [20, 30, 40, 50, 60]})
        result = DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["age"])
        assert len(result) == len(df)

    def test_schema_preserved(self):
        df = _df_num({"age": [20, 30, 40], "salary": [1000, 2000, 3000]})
        result = DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["age"])
        assert result.columns == df.columns

    def test_non_target_columns_untouched(self):
        """Columns outside the selected list must be left exactly as they were."""
        df = _df_str(
            {
                "age": ["20", "30", "40", "50"],
                "email": ["a@a.com", "b@b.com", "c@c.com", "d@d.com"],
            }
        )
        result = DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["age"])
        assert result["email"].to_list() == ["a@a.com", "b@b.com", "c@c.com", "d@d.com"]

    def test_mixed_numeric_and_categorical_columns(self):
        """A single call perturbs numeric and categorical targets with the right mechanism."""
        df = _df_str(
            {
                "age": ["20", "30", "40", "50", "60", "70"],
                "city": ["SP", "RJ", "BH", "SP", "RJ", "BH"],
            }
        )
        result = DifferentialPrivacyMasking(epsilon=1.0).apply_dataframe(df, ["age", "city"])
        assert all(20.0 <= v <= 70.0 for v in result["age"].to_list())
        assert set(result["city"].to_list()) <= {"SP", "RJ", "BH"}


class TestDifferentialPrivacyRegistry:
    def test_registered_under_correct_name(self):
        assert MaskingRegistry.get("differential_privacy") is DifferentialPrivacyMasking

    def test_listed_in_algorithms(self):
        names = [a["name"] for a in MaskingRegistry.list_all()]
        assert "differential_privacy" in names

    def test_metadata_type_is_dataset(self):
        assert DifferentialPrivacyMasking.metadata["type"] == "dataset"

    def test_metadata_has_required_keys(self):
        meta = DifferentialPrivacyMasking.metadata
        for key in ("display_name", "description", "type", "params"):
            assert key in meta

    def test_metadata_exposes_epsilon_range(self):
        epsilon = next(param for param in DifferentialPrivacyMasking.metadata["params"] if param["name"] == "epsilon")
        assert epsilon["constraints"] == {"ge": EPSILON_MIN, "le": EPSILON_MAX}

    @pytest.mark.parametrize("schema", [DifferentialPrivacyRequest, DifferentialPrivacyParams])
    @pytest.mark.parametrize("epsilon", [EPSILON_MIN, EPSILON_MAX])
    def test_schemas_accept_epsilon_bounds(self, schema, epsilon):
        kwargs = {"epsilon": epsilon}
        if schema is DifferentialPrivacyRequest:
            kwargs["columns"] = ["age"]
        assert schema(**kwargs).epsilon == epsilon

    @pytest.mark.parametrize("schema", [DifferentialPrivacyRequest, DifferentialPrivacyParams])
    @pytest.mark.parametrize("epsilon", [0.009, 20.001])
    def test_schemas_reject_epsilon_outside_range(self, schema, epsilon):
        kwargs = {"epsilon": epsilon}
        if schema is DifferentialPrivacyRequest:
            kwargs["columns"] = ["age"]
        with pytest.raises(ValidationError):
            schema(**kwargs)

    def test_params_schema_rejects_zero_epsilon(self):
        with pytest.raises(ValidationError):
            DifferentialPrivacyParams(epsilon=0)

    def test_params_schema_rejects_negative_epsilon(self):
        with pytest.raises(ValidationError):
            DifferentialPrivacyParams(epsilon=-1.0)

    def test_params_schema_accepts_positive_epsilon(self):
        assert DifferentialPrivacyParams(epsilon=0.5).epsilon == 0.5

    def test_params_schema_rejects_epsilon_above_max(self):
        """epsilon above the safe cap (would overflow math.exp) is rejected."""
        with pytest.raises(ValidationError):
            DifferentialPrivacyParams(epsilon=25.0)

    def test_params_schema_accepts_epsilon_at_max(self):
        assert DifferentialPrivacyParams(epsilon=20.0).epsilon == 20.0

    def test_params_schema_accepts_valid_bounds(self):
        params = DifferentialPrivacyParams(epsilon=1.0, bounds={"age": [0, 120]})
        assert params.bounds == {"age": (0.0, 120.0)}

    def test_params_schema_rejects_inverted_bounds(self):
        """bounds with lower >= upper are rejected."""
        with pytest.raises(ValidationError):
            DifferentialPrivacyParams(epsilon=1.0, bounds={"age": [120, 0]})


class TestDifferentialPrivacyEndpoint:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("epsilon", ["0.01", "20"])
    async def test_submit_accepts_epsilon_bounds(self, client, db_dataset, normal_user_token_headers, epsilon):
        with (
            patch("app.services.anonymization.AnonymizationService._dispatch_chain") as mock_chain,
            patch("app.services.anonymization.generate_and_store_key") as mock_key,
        ):
            mock_key.return_value = os.urandom(32)
            response = await client.post(
                f"/api/v1/anonymization/{db_dataset.id}/differential-privacy",
                headers=normal_user_token_headers,
                files={"file": ("test.csv", b"age\n30", "text/csv")},
                data={"columns": "age", "epsilon": epsilon},
            )
        assert response.status_code == 200
        assert mock_chain.call_args.kwargs["params"]["epsilon"] == float(epsilon)

    @pytest.mark.asyncio
    @pytest.mark.parametrize("epsilon", ["0.009", "20.001"])
    async def test_submit_rejects_epsilon_outside_range(self, client, db_dataset, normal_user_token_headers, epsilon):
        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/differential-privacy",
            headers=normal_user_token_headers,
            files={"file": ("test.csv", b"age\n30", "text/csv")},
            data={"columns": "age", "epsilon": epsilon},
        )
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_submit_returns_task_id(self, client, db_dataset, normal_user_token_headers):
        """POST /{id}/differential-privacy must return 200 with a task_id."""
        with (
            patch("app.services.anonymization.AnonymizationService._dispatch_chain") as mock_chain,
            patch("app.services.anonymization.generate_and_store_key") as mock_key,
        ):
            mock_key.return_value = os.urandom(32)

            file_content = b"name,age,city\nAlice,30,SP\nBob,45,RJ\nCarol,25,BH"
            files = {"file": ("test.csv", file_content, "text/csv")}
            data = {"columns": "age,city", "epsilon": "1.0"}

            response = await client.post(
                f"/api/v1/anonymization/{db_dataset.id}/differential-privacy",
                headers=normal_user_token_headers,
                files=files,
                data=data,
            )

        assert response.status_code == 200
        body = response.json()
        assert uuid.UUID(body["task_id"])
        mock_chain.assert_called_once()
        assert mock_chain.call_args.kwargs["task_id"] == body["task_id"]
        assert body["status"] == "PROCESSING"

    @pytest.mark.asyncio
    async def test_submit_invalid_epsilon(self, client, db_dataset, normal_user_token_headers):
        """epsilon=0 must be rejected with 400 before any processing."""
        file_content = b"name,age\nAlice,30"
        files = {"file": ("test.csv", file_content, "text/csv")}
        data = {"columns": "age", "epsilon": "0"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/differential-privacy",
            headers=normal_user_token_headers,
            files=files,
            data=data,
        )
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_submit_epsilon_above_max(self, client, db_dataset, normal_user_token_headers):
        """epsilon above the safe cap must be rejected with 400."""
        file_content = b"name,age\nAlice,30"
        files = {"file": ("test.csv", file_content, "text/csv")}
        data = {"columns": "age", "epsilon": "25"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/differential-privacy",
            headers=normal_user_token_headers,
            files=files,
            data=data,
        )
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_submit_with_bounds(self, client, db_dataset, normal_user_token_headers):
        """A valid explicit-bounds request is accepted and dispatched."""
        with (
            patch("app.services.anonymization.AnonymizationService._dispatch_chain") as mock_chain,
            patch("app.services.anonymization.generate_and_store_key") as mock_key,
        ):
            mock_key.return_value = os.urandom(32)

            file_content = b"name,age,city\nAlice,30,SP\nBob,45,RJ\nCarol,25,BH"
            files = {"file": ("test.csv", file_content, "text/csv")}
            data = {"columns": "age", "epsilon": "1.0", "bounds": '{"age": [0, 120]}'}

            response = await client.post(
                f"/api/v1/anonymization/{db_dataset.id}/differential-privacy",
                headers=normal_user_token_headers,
                files=files,
                data=data,
            )

        assert response.status_code == 200
        mock_chain.assert_called_once()
        assert mock_chain.call_args.kwargs["params"]["bounds"] == {"age": (0.0, 120.0)}

    @pytest.mark.asyncio
    async def test_submit_invalid_bounds_json(self, client, db_dataset, normal_user_token_headers):
        """Malformed bounds JSON must be rejected with 400."""
        file_content = b"name,age\nAlice,30"
        files = {"file": ("test.csv", file_content, "text/csv")}
        data = {"columns": "age", "epsilon": "1.0", "bounds": "not-json"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/differential-privacy",
            headers=normal_user_token_headers,
            files=files,
            data=data,
        )
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_submit_unauthorized(self, client, db_dataset):
        """A request without a token must be rejected with 401."""
        file_content = b"name,age\nAlice,30"
        files = {"file": ("test.csv", file_content, "text/csv")}
        data = {"columns": "age", "epsilon": "1.0"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/differential-privacy",
            files=files,
            data=data,
        )
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_validate_config_valid(self, client, normal_user_token_headers):
        response = await client.post(
            "/api/v1/anonymization/anon/config",
            headers=normal_user_token_headers,
            json={
                "columns": ["age"],
                "algorithm": "differential_privacy",
                "params": {"epsilon": 1.5},
            },
        )
        assert response.status_code == 200
        assert response.json()["message"] == "Configuration is valid."

    @pytest.mark.asyncio
    async def test_validate_config_invalid(self, client, normal_user_token_headers):
        response = await client.post(
            "/api/v1/anonymization/anon/config",
            headers=normal_user_token_headers,
            json={
                "columns": ["age"],
                "algorithm": "differential_privacy",
                "params": {"epsilon": 0},
            },
        )
        assert response.status_code == 400
        assert "epsilon" in response.json()["error"]["details"][0]["field"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("epsilon,status", [(0.01, 200), (20, 200), (0.009, 400), (20.001, 400)])
    async def test_validate_config_epsilon_range(self, client, normal_user_token_headers, epsilon, status):
        response = await client.post(
            "/api/v1/anonymization/anon/config",
            headers=normal_user_token_headers,
            json={"columns": ["age"], "algorithm": "differential_privacy", "params": {"epsilon": epsilon}},
        )
        assert response.status_code == status

    @pytest.mark.asyncio
    async def test_list_algorithms_includes_differential_privacy(self, client, normal_user_token_headers):
        response = await client.get(
            "/api/v1/anonymization/algorithms",
            headers=normal_user_token_headers,
        )
        assert response.status_code == 200
        names = [a["name"] for a in response.json()]
        assert "differential_privacy" in names


class TestDifferentialPrivacyTaskRouting:
    def test_eager_path_perturbs_numeric_within_range(self, tmp_path):
        """
        _apply_masking_eager must route differential privacy through the
        dataset-level path and produce a valid, full-size CSV.
        """
        csv = tmp_path / "test.csv"
        csv.write_text("name,age,city\nAlice,30,SP\nBob,45,RJ\nCarol,25,BH\nDave,60,SP\nEve,40,RJ\n")

        strategy = DifferentialPrivacyMasking(epsilon=1.0)
        df = pl.read_csv(csv, infer_schema=False)
        output_path = _apply_masking_eager(df, ["age", "city"], strategy)

        result = pl.read_parquet(output_path)

        # No rows lost, non-target column preserved.
        assert len(result) == 5
        assert result["name"].to_list() == ["Alice", "Bob", "Carol", "Dave", "Eve"]

        # Numeric column stays within the original range.
        ages = result["age"].to_list()
        assert all(25 <= a <= 60 for a in ages)

        # Categorical column stays within the original domain.
        assert set(result["city"].to_list()) <= {"SP", "RJ", "BH"}

    def test_config_round_trips_through_masking_config(self):
        """The epsilon param survives a MaskingConfig round-trip and builds the strategy."""
        config = MaskingConfig(method="differential_privacy", params={"epsilon": 2.0})
        strategy_cls = MaskingRegistry.get(config.method)
        strategy = strategy_cls(**config.params)
        assert isinstance(strategy, DifferentialPrivacyMasking)
        assert strategy.epsilon == 2.0

    def test_bounds_round_trip_through_masking_config(self):
        """
        bounds survive a MaskingConfig round-trip (as they would after Celery's
        JSON serialization, where tuples arrive as lists) and build the strategy.
        """
        config = MaskingConfig(
            method="differential_privacy",
            params={"epsilon": 1.0, "bounds": {"age": [0, 120]}},
        )
        strategy = MaskingRegistry.get(config.method)(**config.params)
        assert strategy.bounds == {"age": [0, 120]}


def _stream_stats(strategy, df, columns, n_batches):
    """Folds a DataFrame into the streaming accumulator across n_batches slices."""
    acc = strategy.new_stats_accumulator(columns)
    rows = df.height
    step = max(1, (rows + n_batches - 1) // n_batches)
    for start in range(0, rows, step):
        strategy.update_stats(acc, df[start : start + step], columns)
    return strategy.finalize_stats(acc)


class TestDifferentialPrivacyStreamingHooks:
    """Unit tests for the two-pass streaming hooks (no IO)."""

    def test_streaming_numeric_stats_match_eager(self):
        strategy = DifferentialPrivacyMasking(epsilon=1.0)
        df = _df_str({"age": ["10", "20", "30", "40", "50"]})

        eager = strategy._stats_from_series(df["age"])
        streamed = _stream_stats(strategy, df, ["age"], n_batches=3)["age"]

        assert streamed == {"numeric": True, "lo": 10.0, "hi": 50.0}
        assert streamed == eager

    def test_streaming_categorical_domain_matches_eager(self):
        strategy = DifferentialPrivacyMasking(epsilon=1.0)
        df = _df_str({"city": ["SP", "RJ", "SP", "BH", "RJ"]})

        eager = set(strategy._stats_from_series(df["city"])["vals"])
        streamed = _stream_stats(strategy, df, ["city"], n_batches=2)["city"]

        assert streamed["numeric"] is False
        assert set(streamed["vals"]) == {"SP", "RJ", "BH"} == eager

    def test_empty_strings_do_not_break_numeric_detection(self):
        """A numeric column with null cells (empty fields) is still numeric."""
        strategy = DifferentialPrivacyMasking(epsilon=1.0)
        df = _df_str({"age": ["10", None, "30", None, "50"]})

        stats = _stream_stats(strategy, df, ["age"], n_batches=2)["age"]
        assert stats == {"numeric": True, "lo": 10.0, "hi": 50.0}

    def test_any_non_numeric_value_makes_column_categorical(self):
        strategy = DifferentialPrivacyMasking(epsilon=1.0)
        df = _df_str({"col": ["10", "20", "oops", "40"]})

        stats = _stream_stats(strategy, df, ["col"], n_batches=2)["col"]
        assert stats["numeric"] is False

    def test_high_cardinality_categorical_fails_closed(self):
        """
        A categorical column above the cardinality limit must fail the task,
        never silently pass through unmasked (streaming path).
        """
        from app.core.exceptions import HighCardinalityColumnException

        strategy = DifferentialPrivacyMasking(epsilon=1.0)
        df = _df_str({"id": ["a", "b", "c", "d", "e"]})

        with (
            patch("app.services.strategies.differential_privacy.MAX_CATEGORICAL_CARDINALITY", 3),
            pytest.raises(HighCardinalityColumnException),
        ):
            _stream_stats(strategy, df, ["id"], n_batches=2)

    def test_apply_with_stats_numeric_within_global_range(self):
        strategy = DifferentialPrivacyMasking(epsilon=1.0)
        df = _df_str({"age": ["10", "20", "30"]})
        stats = {"age": {"numeric": True, "lo": 0.0, "hi": 100.0}}

        result = strategy.apply_with_stats(df, ["age"], stats)
        assert all(0.0 <= v <= 100.0 for v in result["age"].to_list())

    def test_apply_with_stats_categorical_within_domain(self):
        strategy = DifferentialPrivacyMasking(epsilon=1.0)
        df = _df_str({"city": ["SP", "RJ", "BH", "SP"]})
        stats = {"city": {"numeric": False, "vals": ["SP", "RJ", "BH"]}}

        result = strategy.apply_with_stats(df, ["city"], stats)
        assert set(result["city"].to_list()) <= {"SP", "RJ", "BH"}

    def test_apply_with_stats_passes_through_out_of_domain_values(self):
        """
        With an incomplete domain, a value not in vals must be passed through
        unchanged (not silently nulled), and nulls must stay null.
        """
        strategy = DifferentialPrivacyMasking(epsilon=1.0)
        df = pl.DataFrame({"city": ["SP", "RJ", "UNKNOWN", None]}).with_columns(pl.col("city").cast(pl.Utf8))
        stats = {"city": {"numeric": False, "vals": ["SP", "RJ"]}}  # omits unknown

        out = strategy.apply_with_stats(df, ["city"], stats)["city"].to_list()
        assert out[2] == "UNKNOWN"  # out-of-domain value preserved, not nulled
        assert out[3] is None  # null stays null
        assert out[0] in {"SP", "RJ"} and out[1] in {"SP", "RJ"}


def _encrypt_csv_to_file(path, text: str, key: bytes) -> None:
    """Writes a CSV as a chunked-encrypted .enc file, mirroring _save_temp_file."""
    aesgcm = AESGCM(key)
    with open(path, "wb") as f:
        f.write(encrypt_chunk(aesgcm, text.encode("utf-8"), 0, is_last=False))
        f.write(encrypt_chunk(aesgcm, b"", 1, is_last=True))


class TestDifferentialPrivacyStreamingEndToEnd:
    """End-to-end tests of _apply_dataset_streaming over a real encrypted file."""

    def test_streaming_output_matches_shape_and_domain(self, tmp_path, monkeypatch):
        # Force several batches to exercise the folding across passes.
        monkeypatch.setattr(settings, "STREAM_BATCH_SIZE", 2)

        key = os.urandom(32)
        enc_path = str(tmp_path / "data.csv.enc")
        _encrypt_csv_to_file(
            enc_path,
            "name,age,city\nAlice,30,SP\nBob,45,RJ\nCarol,25,BH\nDave,60,SP\nEve,40,RJ\n",
            key,
        )

        config = MaskingConfig(method="differential_privacy", params={"epsilon": 1.0})
        timing = JobTiming("stream-job", 1)
        output_path = _apply_dataset_streaming(enc_path, key, ["age", "city"], config, 1, Format.CSV, timing=timing)
        assert {"validation_parsing", "anonymization", "output_artifact_generation"} <= set(timing.data["phases"])
        assert all(phase["duration_ms"] >= 0 for phase in timing.data["phases"].values())

        result = pl.read_parquet(output_path)

        assert len(result) == 5
        assert result["name"].to_list() == ["Alice", "Bob", "Carol", "Dave", "Eve"]
        # Numeric column clipped to the global range (min/max over all batches).
        assert all(25 <= a <= 60 for a in result["age"].to_list())
        # Categorical column stays within the global domain.
        assert set(result["city"].to_list()) <= {"SP", "RJ", "BH"}

    def test_streaming_honours_public_bounds(self, tmp_path, monkeypatch):
        """
        Public per-column bounds must flow through the two-pass streaming path,
        overriding the observed min/max used for sensitivity.

        The age column is constant (50), so under the observed-range fallback it
        has no range and would be left untouched. With explicit wider bounds the
        Laplace scale comes from those bounds instead, so values actually get
        perturbed while staying clipped to the bounds — proving the override
        reaches _laplace_column even in streaming mode.
        """
        monkeypatch.setattr(settings, "STREAM_BATCH_SIZE", 2)

        key = os.urandom(32)
        enc_path = str(tmp_path / "data.csv.enc")
        _encrypt_csv_to_file(
            enc_path,
            "name,age\nAlice,50\nBob,50\nCarol,50\nDave,50\nEve,50\nFrank,50\n",
            key,
        )

        config = MaskingConfig(
            method="differential_privacy",
            params={"epsilon": 0.5, "bounds": {"age": [0, 100]}},
        )
        output_path = _apply_dataset_streaming(enc_path, key, ["age"], config, 1, Format.CSV)

        result = pl.read_parquet(output_path)
        ages = result["age"].to_list()
        assert len(ages) == 6
        # Bounds drive the sensitivity, so a constant column still gets noise...
        assert any(a != 50.0 for a in ages)
        # ...and every value stays clipped to the public bounds.
        assert all(0.0 <= a <= 100.0 for a in ages)

    def test_streaming_preserves_empty_numeric_cells_as_null(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "STREAM_BATCH_SIZE", 2)

        key = os.urandom(32)
        enc_path = str(tmp_path / "data.csv.enc")
        _encrypt_csv_to_file(
            enc_path,
            "name,age\nAlice,10\nBob,\nCarol,30\nDave,\nEve,50\n",  # two empty age cells
            key,
        )

        config = MaskingConfig(method="differential_privacy", params={"epsilon": 1.0})
        output_path = _apply_dataset_streaming(enc_path, key, ["age"], config, 1, Format.CSV)

        result = pl.read_parquet(output_path)
        ages = result["age"].to_list()
        assert len(ages) == 5
        # The empty cells stay null; the column is still treated as numeric.
        assert ages[1] is None and ages[3] is None
        for a in (ages[0], ages[2], ages[4]):
            assert a is not None and 10 <= a <= 50

    def test_streaming_header_only_file(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "STREAM_BATCH_SIZE", 2)

        key = os.urandom(32)
        enc_path = str(tmp_path / "empty.csv.enc")
        _encrypt_csv_to_file(enc_path, "name,age,city\n", key)

        config = MaskingConfig(method="differential_privacy", params={"epsilon": 1.0})
        output_path = _apply_dataset_streaming(enc_path, key, ["age", "city"], config, 1, Format.CSV)

        result = pl.read_parquet(output_path)
        assert result.columns == ["name", "age", "city"]
        assert len(result) == 0

    def test_streaming_rejects_ragged_rows(self, tmp_path, monkeypatch):
        from app.core.exceptions import MalformedDatasetException

        monkeypatch.setattr(settings, "STREAM_BATCH_SIZE", 2)

        key = os.urandom(32)
        enc_path = str(tmp_path / "ragged.csv.enc")
        _encrypt_csv_to_file(enc_path, "name,age\nAlice,30\nBob\n", key)

        config = MaskingConfig(method="differential_privacy", params={"epsilon": 1.0})
        with pytest.raises(MalformedDatasetException):
            _apply_dataset_streaming(enc_path, key, ["age"], config, 1, Format.CSV)


class TestStreamWriterCleanup:
    """The shared streaming writer must not leak orphan files when it fails."""

    def test_removes_partial_output_on_midstream_error(self):
        """
        A failure after the first batch has been written must leave no file
        behind: the caller never learns output_path when the writer raises, so
        the writer has to clean up its own partial output.
        """
        from app.core.exceptions import MalformedDatasetException
        from app.tasks.dataset import _stream_masked_batches_to_parquet

        def batches():
            # First batch writes fine; the stream then fails partway through.
            yield ["a"], _df_str({"a": ["1", "2"]})
            raise MalformedDatasetException("boom after the first batch")

        before = set(glob.glob(str(settings.PROCESSED_DIR / "*")))
        with pytest.raises(MalformedDatasetException):
            _stream_masked_batches_to_parquet(batches(), lambda df: df)
        after = set(glob.glob(str(settings.PROCESSED_DIR / "*")))
        assert after == before  # partial file cleaned up, no orphan left
