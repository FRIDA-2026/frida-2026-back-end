import glob
import math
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
from app.schemas.anonymization import MaskingConfig
from app.services.formats.base import Format
from app.services.strategies.base import MaskingRegistry
from app.services.strategies.df_gauss import (
    DFGaussMasking,
    DFGaussParams,
)
from app.tasks.dataset import _apply_dataset_streaming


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
    """
    monkeypatch.setattr(
        DFGaussMasking,
        "_default_rng",
        staticmethod(lambda: np.random.default_rng(12345)),
    )
    yield


def _df_str(data: dict) -> pl.DataFrame:
    return pl.DataFrame(data).with_columns(pl.all().cast(pl.Utf8))


def _df_num(data: dict) -> pl.DataFrame:
    return pl.DataFrame(data)


class TestDFGaussCalibration:
    def test_empirical_noise_calibration(self, monkeypatch):
        """
        Verify that the real OS CSPRNG Box-Muller path produces noise centered at ~0
        with standard deviation strictly calibrated to the theoretical sigma formula.
        """
        # Undo the deterministic seed to test true Box-Muller logic
        monkeypatch.undo() 
        epsilon = 0.5
        delta = 1e-5
        sensitivity = 1.0
        
        strategy = DFGaussMasking(epsilon=epsilon, delta=delta)
        theoretical_sigma = sensitivity * math.sqrt(2.0 * math.log(1.25 / delta)) / epsilon
        
        # Draw a very large sample to converge on theoretical moments
        noise = strategy._gaussian_noise(theoretical_sigma, 100_000)
        
        # Empirical mean should be near 0
        assert abs(np.mean(noise)) < 0.1
        # Empirical std deviation should be tightly bounded to the calculated sigma
        assert abs(np.std(noise) - theoretical_sigma) < 0.1


class TestDFGaussNumeric:
    def test_noisy_values_stay_within_column_range(self):
        df = _df_num({"salary": [1000, 2000, 3000, 4000, 5000]})
        result = DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["salary"])
        out = result["salary"].to_list()
        assert all(1000 <= v <= 5000 for v in out)

    def test_numeric_output_respects_original_dtype(self):
        df = _df_num({"age": [20, 30, 40, 50], "score": [1.5, 2.5, 3.5, 4.5]})
        result = DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["age", "score"])
        assert result["age"].dtype == pl.Int64
        assert result["score"].dtype == pl.Float64

    def test_integer_output_is_whole_numbers(self):
        df = _df_num({"age": [20, 30, 40, 50]})
        result = DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["age"])
        for v in result["age"].to_list():
            assert isinstance(v, int), f"Expected int, got {type(v).__name__}: {v}"

    def test_numeric_values_rounded_to_two_decimals(self):
        df = _df_num({"score": [10.0, 20.0, 30.0, 40.0, 50.0]})
        result = DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["score"])
        for v in result["score"].to_list():
            assert round(v, 2) == v

    def test_single_distinct_value_unchanged(self):
        """A column with no range (hi <= lo) cannot be perturbed and is left as-is."""
        df = _df_num({"const": [42, 42, 42, 42]})
        result = DFGaussMasking(epsilon=0.1, delta=1e-5).apply_dataframe(df, ["const"])
        assert result["const"].to_list() == [42, 42, 42, 42]

    def test_all_null_numeric_unchanged(self):
        df = pl.DataFrame({"age": [None, None, None]}, schema={"age": pl.Float64})
        result = DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["age"])
        assert result["age"].to_list() == [None, None, None]

    def test_numeric_string_column_treated_as_numeric(self):
        df = _df_str({"age": ["20", "30", "40", "50"]})
        result = DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["age"])
        out = result["age"].to_list()
        assert all(20.0 <= v <= 50.0 for v in out)

    def test_lower_epsilon_adds_more_noise(self):
        values = list(range(0, 1000))
        df = _df_num({"x": values})

        rng1 = np.random.default_rng(7)
        rng2 = np.random.default_rng(7)

        low_priv = DFGaussMasking(epsilon=0.9, delta=1e-5, rng=rng1).apply_dataframe(df, ["x"])
        high_priv = DFGaussMasking(epsilon=0.1, delta=1e-5, rng=rng2).apply_dataframe(df, ["x"])

        orig = df["x"].cast(pl.Float64)
        dist_low = (low_priv["x"] - orig).abs().mean()
        dist_high = (high_priv["x"] - orig).abs().mean()
        assert dist_high > dist_low

    def test_explicit_bounds_ignore_observed_range(self):
        df = _df_num({"x": [50.0] * 200})
        result = DFGaussMasking(epsilon=0.5, delta=1e-5, bounds={"x": (0.0, 100.0)}).apply_dataframe(df, ["x"])
        out = result["x"].to_list()
        assert any(v != 50.0 for v in out)
        assert all(0.0 <= v <= 100.0 for v in out)


class TestDFGaussSecureRandomness:
    def test_os_urandom_path_perturbs_within_range(self, monkeypatch):
        # We temporarily remove the mock to test the os.urandom fallback path
        monkeypatch.undo()
        strategy = DFGaussMasking(epsilon=0.5, delta=1e-5)

        original = [10, 20, 30, 40, 50, 60, 70, 80]
        df = _df_num({"age": original})
        out = strategy.apply_dataframe(df, ["age"])["age"].to_list()

        assert len(out) == 8
        assert all(10 <= v <= 80 for v in out)
        # The Gaussian noise is so large that it forces almost all values
        # to clip at the limits (10 or 80). It is enough to ensure that
        # the original ordering has been destroyed (perturbed).
        assert out != original


class TestDFGaussCategorical:
    def test_output_values_drawn_from_original_domain(self):
        df = _df_str({"city": ["SP", "RJ", "BH", "SP", "RJ", "BH"] * 5})
        result = DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["city"])
        domain = {"SP", "RJ", "BH"}
        assert set(result["city"].to_list()) <= domain

    def test_single_unique_value_unchanged(self):
        df = _df_str({"city": ["SP", "SP", "SP"]})
        result = DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["city"])
        assert result["city"].to_list() == ["SP", "SP", "SP"]

    def test_categorical_dtype_preserved(self):
        df = _df_str({"city": ["SP", "RJ", "BH", "SP"]})
        result = DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["city"])
        assert result["city"].dtype == df["city"].dtype


class TestDFGaussDataFrame:
    def test_raises_on_missing_column(self):
        df = _df_num({"age": [20, 30]})
        with pytest.raises(ValueError, match="columns not found"):
            DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["age", "nonexistent"])

    def test_row_count_preserved(self):
        df = _df_num({"age": [20, 30, 40, 50, 60]})
        result = DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["age"])
        assert len(result) == len(df)

    def test_non_target_columns_untouched(self):
        df = _df_str(
            {
                "age": ["20", "30", "40", "50"],
                "email": ["a@a.com", "b@b.com", "c@c.com", "d@d.com"],
            }
        )
        result = DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["age"])
        assert result["email"].to_list() == ["a@a.com", "b@b.com", "c@c.com", "d@d.com"]

    def test_mixed_numeric_and_categorical_columns(self):
        df = _df_str(
            {
                "age": ["20", "30", "40", "50", "60", "70"],
                "city": ["SP", "RJ", "BH", "SP", "RJ", "BH"],
            }
        )
        result = DFGaussMasking(epsilon=0.5, delta=1e-5).apply_dataframe(df, ["age", "city"])
        assert all(20.0 <= v <= 70.0 for v in result["age"].to_list())
        assert set(result["city"].to_list()) <= {"SP", "RJ", "BH"}


class TestDFGaussRegistry:
    def test_registered_under_correct_name(self):
        assert MaskingRegistry.get("df_gauss") is DFGaussMasking

    def test_listed_in_algorithms(self):
        names = [a["name"] for a in MaskingRegistry.list_all()]
        assert "df_gauss" in names

    def test_metadata_type_is_dataset(self):
        assert DFGaussMasking.metadata["type"] == "dataset"

    def test_params_schema_rejects_negative_delta(self):
        with pytest.raises(ValidationError):
            DFGaussParams(epsilon=0.5, delta=-0.1)

    def test_params_schema_rejects_delta_above_one(self):
        with pytest.raises(ValidationError):
            DFGaussParams(epsilon=0.5, delta=1.5)
            
    def test_params_schema_rejects_epsilon_geq_1(self):
        with pytest.raises(ValidationError):
            DFGaussParams(epsilon=1.0)
            
    def test_params_schema_accepts_valid_delta_default(self):
        params = DFGaussParams(epsilon=0.5)
        assert params.delta == 1e-5


class TestDFGaussEndpoint:
    @pytest.mark.asyncio
    @pytest.mark.parametrize("epsilon", ["0.01", "0.99"])
    async def test_submit_accepts_epsilon_bounds(self, client, db_dataset, normal_user_token_headers, epsilon):
        with (
            patch("app.services.anonymization.AnonymizationService._dispatch_chain") as mock_chain,
            patch("app.services.anonymization.generate_and_store_key") as mock_key,
        ):
            mock_key.return_value = os.urandom(32)
            response = await client.post(
                f"/api/v1/anonymization/{db_dataset.id}/df-gauss",
                headers=normal_user_token_headers,
                files={"file": ("test.csv", b"age\n30", "text/csv")},
                data={"columns": "age", "epsilon": epsilon, "delta": "1e-5"},
            )
        assert response.status_code == 200
        assert mock_chain.call_args.kwargs["params"]["epsilon"] == float(epsilon)
        assert mock_chain.call_args.kwargs["params"]["delta"] == float("1e-5")

    @pytest.mark.asyncio
    async def test_submit_returns_task_id(self, client, db_dataset, normal_user_token_headers):
        with (
            patch("app.services.anonymization.AnonymizationService._dispatch_chain") as mock_chain,
            patch("app.services.anonymization.generate_and_store_key") as mock_key,
        ):
            mock_key.return_value = os.urandom(32)
            file_content = b"name,age,city\nAlice,30,SP\nBob,45,RJ\nCarol,25,BH"
            files = {"file": ("test.csv", file_content, "text/csv")}
            data = {"columns": "age,city", "epsilon": "0.5", "delta": "1e-5"}

            response = await client.post(
                f"/api/v1/anonymization/{db_dataset.id}/df-gauss",
                headers=normal_user_token_headers,
                files=files,
                data=data,
            )

        assert response.status_code == 200
        body = response.json()
        assert uuid.UUID(body["task_id"])
        mock_chain.assert_called_once()
        assert body["status"] == "PROCESSING"

    @pytest.mark.asyncio
    async def test_validate_config_df_gauss_valid_default_delta(self, client, normal_user_token_headers):
        response = await client.post(
            "/api/v1/anonymization/anon/config",
            headers=normal_user_token_headers,
            json={"columns": ["age"], "algorithm": "df_gauss", "params": {"epsilon": 0.5}},
        )
        assert response.status_code == 200

    @pytest.mark.asyncio
    async def test_validate_config_df_gauss_invalid_epsilon(self, client, normal_user_token_headers):
        response = await client.post(
            "/api/v1/anonymization/anon/config",
            headers=normal_user_token_headers,
            json={"columns": ["age"], "algorithm": "df_gauss", "params": {"epsilon": 1.5}},
        )
        assert response.status_code == 400


def _encrypt_csv_to_file(path, text: str, key: bytes) -> None:
    aesgcm = AESGCM(key)
    with open(path, "wb") as f:
        f.write(encrypt_chunk(aesgcm, text.encode("utf-8"), 0, is_last=False))
        f.write(encrypt_chunk(aesgcm, b"", 1, is_last=True))


class TestDFGaussStreamingEndToEnd:
    def test_streaming_output_matches_shape_and_domain(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "STREAM_BATCH_SIZE", 2)

        key = os.urandom(32)
        enc_path = str(tmp_path / "data.csv.enc")
        _encrypt_csv_to_file(
            enc_path,
            "name,age,city\nAlice,30,SP\nBob,45,RJ\nCarol,25,BH\nDave,60,SP\nEve,40,RJ\n",
            key,
        )

        config = MaskingConfig(method="df_gauss", params={"epsilon": 0.5, "delta": 1e-5})
        output_path = _apply_dataset_streaming(enc_path, key, ["age", "city"], config, 1, Format.CSV)

        result = pl.read_parquet(output_path)
        assert len(result) == 5
        assert all(25 <= a <= 60 for a in result["age"].to_list())
        assert set(result["city"].to_list()) <= {"SP", "RJ", "BH"}
