import glob
import io
import os
import sqlite3
import uuid
from unittest.mock import AsyncMock, patch

import polars as pl
import pytest
from pydantic import ValidationError

from app.core.config import settings
from app.core.exceptions import DatasetValidationException
from app.models.dataset import DatasetStatus
from app.schemas.anonymization import MaskingConfig
from app.services.formats.base import Format
from app.services.strategies.base import MaskingRegistry
from app.services.strategies.k_anonymity import KAnonymityMasking, KAnonymityParams
from app.tasks.dataset import (
    _apply_masking_columnwise,
    _apply_masking_eager,
    _extract_column_stats,
    _normalize_empty_string_values,
    _open_decrypted_source,
    _read_validation_header,
)


def test_normalize_empty_string_values_preserves_numeric_columns():
    frame = pl.DataFrame({"AGEP": [25.0, None], "workclass": ["", "Private"]})

    normalized = _normalize_empty_string_values(frame, ["AGEP", "workclass"])

    assert normalized.schema["AGEP"] == pl.Float64
    assert normalized["AGEP"].to_list() == [25.0, None]
    assert normalized["workclass"].to_list() == [None, "Private"]


@pytest.fixture(autouse=True)
def cleanup_generated_files():
    before = set(glob.glob(str(settings.TEMP_DIR / "*")))
    yield
    after = set(glob.glob(str(settings.TEMP_DIR / "*")))
    new_files = after - before
    for f in new_files:
        try:
            if os.path.isfile(f):
                os.remove(f)
        except Exception:
            pass


@pytest.mark.asyncio
async def test_submit_anonymization_proportional(client, test_user, db_dataset, normal_user_token_headers):
    with (
        patch("app.services.anonymization.AnonymizationService._dispatch_chain") as mock_chain,
        patch("app.services.anonymization.generate_and_store_key") as mock_key,
    ):
        mock_chain.return_value = "mock-task-id-123"
        mock_key.return_value = os.urandom(32)  # simulate AES key

        file_content = b"firstname,lastname,email\njoao,silva,joao@test.com"
        files = {"file": ("test.csv", file_content, "text/csv")}
        data = {"columns": "email", "alpha": "0.5"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/proportional",
            headers=normal_user_token_headers,
            files=files,
            data=data,
        )

        assert response.status_code == 200
        assert "task_id" in response.json()


@pytest.mark.asyncio
async def test_submit_anonymization_structure_aware(client, test_user, db_dataset, normal_user_token_headers):
    with (
        patch("app.services.anonymization.AnonymizationService._dispatch_chain") as mock_chain,
        patch("app.services.anonymization.generate_and_store_key") as mock_key,
    ):
        mock_chain.return_value = "mock-task-id-456"
        mock_key.return_value = os.urandom(32)

        file_content = b"firstname,lastname,cpf\njoao,silva,12345678900"
        files = {"file": ("test.csv", file_content, "text/csv")}
        data = {"columns": "cpf", "p": "3", "q": "2"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/structure-aware",
            headers=normal_user_token_headers,
            files=files,
            data=data,
        )

        assert response.status_code == 200
        assert "task_id" in response.json()


@pytest.mark.asyncio
async def test_list_algorithms(client, normal_user_token_headers):
    response = await client.get("/api/v1/anonymization/algorithms", headers=normal_user_token_headers)
    assert response.status_code == 200
    data = response.json()
    names = [algo["name"] for algo in data]
    assert "proportional" in names
    assert "structure_aware" in names


@pytest.mark.asyncio
async def test_validate_config_endpoint(client, normal_user_token_headers):
    response = await client.post(
        "/api/v1/anonymization/anon/config",
        headers=normal_user_token_headers,
        json={"columns": ["email"], "algorithm": "proportional", "params": {"alpha": 0.8}},
    )
    assert response.status_code == 200
    assert response.json()["message"] == "Configuration is valid."


@pytest.mark.asyncio
async def test_validate_config_invalid_params(client, normal_user_token_headers):
    response = await client.post(
        "/api/v1/anonymization/anon/config",
        headers=normal_user_token_headers,
        json={"columns": ["email"], "algorithm": "proportional", "params": {"alpha": 5.0}},
    )
    assert response.status_code == 400
    assert "alpha" in response.json()["error"]["details"][0]["field"]


@pytest.mark.asyncio
async def test_submit_anonymization_exceeds_max_size(
    client, test_user, db_dataset, normal_user_token_headers, monkeypatch
):
    """Test: upload larger than MAX_UPLOAD_SIZE_MB is rejected."""
    monkeypatch.setattr(settings, "MAX_UPLOAD_SIZE_MB", 0)  # reject anything > 0 bytes

    with (
        patch("app.services.anonymization.AnonymizationService._dispatch_chain") as mock_chain,
        patch("app.services.anonymization.generate_and_store_key") as mock_key,
    ):
        mock_chain.return_value = "mock-task-id-123"
        mock_key.return_value = os.urandom(32)

        files = {"file": ("test.csv", b"a,b,c\n1,2,3", "text/csv")}
        data = {"columns": "email", "alpha": "0.5"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/proportional",
            headers=normal_user_token_headers,
            files=files,
            data=data,
        )

        assert response.status_code == 400
        assert "exceeds maximum size" in response.text.lower()


@pytest.mark.asyncio
async def test_anonymization_unauthorized(client, db_dataset):
    response = await client.post(f"/api/v1/anonymization/{db_dataset.id}/proportional")
    assert response.status_code == 401


#
# KAnonymity tests
#


def _df_str(data: dict) -> pl.DataFrame:
    """Creates a DataFrame with all columns as Utf8 (simulates a CSV read as text)."""
    return pl.DataFrame(data).with_columns(pl.all().cast(pl.Utf8))


def _df_num(data: dict) -> pl.DataFrame:
    """Creates a DataFrame with native numeric values."""
    return pl.DataFrame(data)


class TestKAnonymityCore:
    def test_single_categorical_value_unchanged(self):
        """A partition with a single categorical value must keep the label equal to the value."""
        df = _df_str({"city": ["SP", "SP", "SP"], "age": ["30", "30", "30"]})
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])
        assert result["city"].to_list() == ["SP", "SP", "SP"]
        assert result["age"].to_list() == ["30", "30", "30"]

    def test_categorical_generalisation_pipe_separated(self):
        """
        When a categorical partition covers multiple values,
        the label must be the sorted values separated by '|'.
        """
        df = _df_str(
            {
                "city": ["SP", "SP", "RJ", "RJ"],
                "age": ["30", "30", "40", "40"],
            }
        )
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city"])
        # Mondrian can keep them separate or unify them depending on the span;
        # what matters is that each resulting value is either the original value
        # or a pipe-separated set of valid values.
        for val in result["city"].to_list():
            assert all(v in ("SP", "RJ") for v in val.split("|"))

    def test_all_rows_in_same_partition_categorical(self):
        """
        With k greater than half of the dataset, all rows end up in the same partition
        and receive the generalization with all unique values.
        """
        df = _df_str({"city": ["SP", "RJ", "BH", "SP"]})
        result = KAnonymityMasking(k=4).apply_dataframe(df, ["city"])
        unique_results = set(result["city"].to_list())
        assert len(unique_results) == 1
        label = unique_results.pop()
        assert set(label.split("|")) == {"BH", "RJ", "SP"}

    def test_numeric_single_value_no_range(self):
        """A partition with a single numeric value must display the number without a range."""
        df = _df_num({"age": [30, 30, 30], "salary": [5000, 5000, 5000]})
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["age"])
        assert result["age"].to_list() == ["30", "30", "30"]

    def test_numeric_generalisation_range_format(self):
        """A numeric partition with min != max must use the 'min-max' format."""
        df = _df_num({"age": [20, 20, 40, 40]})
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["age"])
        for val in result["age"].to_list():
            if "-" in val:
                parts = val.split("-")
                assert len(parts) == 2
                assert all(p.strip().lstrip("-").replace(".", "").isdigit() for p in parts)

    def test_numeric_all_same_partition_range(self):
        """
        With k equal to the dataset size, all rows end up in the same partition
        and receive the global min-max range.
        """
        df = _df_num({"age": [20, 30, 40, 50]})
        result = KAnonymityMasking(k=4).apply_dataframe(df, ["age"])
        unique_results = set(result["age"].to_list())
        assert len(unique_results) == 1
        assert unique_results.pop() == "20-50"

    def test_numeric_string_column_treated_as_numeric(self):
        """A Utf8 column with numeric content must be generalized as a number."""
        df = _df_str({"age": ["20", "20", "40", "40"]})
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["age"])
        for val in result["age"].to_list():
            assert "|" not in val

    def test_row_order_preserved(self):
        """The original row order must be preserved in the output."""
        df = _df_num({"age": [50, 20, 35, 20], "salary": [1000, 2000, 1500, 2000]})
        expected_salary = df["salary"].to_list()
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["age"])
        assert result["salary"].to_list() == expected_salary
        assert len(result) == len(df)

    def test_non_qi_columns_untouched(self):
        """Columns outside the QI list must not be altered."""
        df = _df_str(
            {
                "city": ["SP", "SP", "RJ", "RJ"],
                "age": ["30", "30", "40", "40"],
                "email": ["a@a.com", "b@b.com", "c@c.com", "d@d.com"],
            }
        )
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])
        assert result["email"].to_list() == ["a@a.com", "b@b.com", "c@c.com", "d@d.com"]

    def test_schema_preserved(self):
        """The output DataFrame must have the exact same columns as the input."""
        df = _df_str({"city": ["SP", "SP"], "age": ["30", "30"], "salary": ["5000", "6000"]})
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])
        assert result.columns == df.columns

    def test_no_auxiliary_columns_leaked(self):
        """Internal columns (__row_idx__, etc.) must not appear in the output."""
        df = _df_str({"city": ["SP", "SP"], "age": ["30", "30"]})
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])
        for col in result.columns:
            assert not col.startswith("__")

    def test_output_row_count_equals_input(self):
        """The number of rows in the output must be equal to the input."""
        df = _df_str({"city": ["SP", "RJ", "BH", "SP", "RJ"], "age": ["30", "40", "50", "30", "40"]})
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])
        assert len(result) == len(df)

    def test_raises_on_missing_column(self):
        """A ValueError must be raised if a QI column does not exist in the DataFrame."""
        df = _df_str({"city": ["SP"]})
        with pytest.raises(ValueError, match="columns not found"):
            KAnonymityMasking(k=2).apply_dataframe(df, ["city", "nonexistent"])

    def test_k2_minimum_partition_size(self):
        """No partition in the output should have fewer than k rows with the same QI label."""
        df = _df_str(
            {
                "city": ["SP", "SP", "SP", "RJ", "RJ"],
                "age": ["30", "30", "30", "40", "40"],
            }
        )
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])

        counts = result.group_by(["city", "age"]).len().get_column("len").to_list()
        assert all(c >= 2 for c in counts)

    def test_k3_minimum_partition_size(self):
        """With k=3, every partition must have at least 3 rows with the same QI label."""
        df = _df_str(
            {
                "city": ["SP", "SP", "SP", "RJ", "RJ", "RJ"],
                "age": ["30", "30", "30", "40", "40", "40"],
            }
        )
        result = KAnonymityMasking(k=3).apply_dataframe(df, ["city", "age"])
        counts = result.group_by(["city", "age"]).len().get_column("len").to_list()
        assert all(c >= 3 for c in counts)

    def test_small_dataset_no_split(self):
        """
        A dataset with fewer than 2k rows should not be partitioned —
        everyone receives the global generalization.
        """
        df = _df_num({"age": [20, 40]})
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["age"])
        unique = set(result["age"].to_list())
        assert len(unique) == 1


class TestKAnonymityRegistry:
    def test_registered_under_correct_name(self):
        strategy_cls = MaskingRegistry.get("k_anonymity")
        assert strategy_cls is KAnonymityMasking

    def test_listed_in_algorithms(self):
        names = [a["name"] for a in MaskingRegistry.list_all()]
        assert "k_anonymity" in names

    def test_metadata_type_is_dataset(self):
        """The frontend uses metadata.type to render the correct UI."""
        assert KAnonymityMasking.metadata["type"] == "dataset"

    def test_metadata_has_required_keys(self):
        meta = KAnonymityMasking.metadata
        for key in ("display_name", "description", "type", "params"):
            assert key in meta

    def test_params_schema_rejects_k_less_than_2(self):
        with pytest.raises(ValidationError):
            KAnonymityParams(k=1)

    def test_params_schema_rejects_k_zero(self):
        with pytest.raises(ValidationError):
            KAnonymityParams(k=0)

    def test_params_schema_accepts_k_2(self):
        valid = KAnonymityParams(k=2)
        assert valid.k == 2

    def test_params_schema_accepts_large_k(self):
        valid = KAnonymityParams(k=100)
        assert valid.k == 100


class TestKAnonymityEndpoint:
    @pytest.mark.asyncio
    async def test_submit_k_anonymity_returns_task_id(self, client, db_dataset, normal_user_token_headers):
        """POST /{id}/k-anonymity must return 200 with a task_id."""
        with (
            patch("app.services.anonymization.AnonymizationService._dispatch_chain") as mock_chain,
            patch("app.services.anonymization.generate_and_store_key") as mock_key,
        ):
            mock_key.return_value = os.urandom(32)

            file_content = b"name,city,age,email\nAlice,SP,30,a@a.com\nBob,SP,30,b@b.com\nCarol,RJ,45,c@c.com"
            files = {"file": ("test.csv", file_content, "text/csv")}
            data = {"columns": "name,city", "k": "2"}

            response = await client.post(
                f"/api/v1/anonymization/{db_dataset.id}/k-anonymity",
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
    async def test_submit_k_anonymity_invalid_k(self, client, db_dataset, normal_user_token_headers):
        """k=1 must be rejected with 400 before processing the file."""
        file_content = b"name,city\nAlice,SP"
        files = {"file": ("test.csv", file_content, "text/csv")}
        data = {"columns": "name,city", "k": "1"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/k-anonymity",
            headers=normal_user_token_headers,
            files=files,
            data=data,
        )
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_submit_k_anonymity_unauthorized(self, client, db_dataset):
        """A request without a token must be rejected with 401."""
        file_content = b"name,city\nAlice,SP"
        files = {"file": ("test.csv", file_content, "text/csv")}
        data = {"columns": "name", "k": "2"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/k-anonymity",
            files=files,
            data=data,
        )
        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_validate_config_k_anonymity(self, client, normal_user_token_headers):
        """/anon/config must accept valid k-anonymity params."""
        response = await client.post(
            "/api/v1/anonymization/anon/config",
            headers=normal_user_token_headers,
            json={
                "columns": ["name", "city"],
                "algorithm": "k_anonymity",
                "params": {"k": 3},
            },
        )
        assert response.status_code == 200
        assert response.json()["message"] == "Configuration is valid."

    @pytest.mark.asyncio
    async def test_validate_config_k_anonymity_invalid(self, client, normal_user_token_headers):
        """/anon/config must reject k < 2."""
        response = await client.post(
            "/api/v1/anonymization/anon/config",
            headers=normal_user_token_headers,
            json={
                "columns": ["name"],
                "algorithm": "k_anonymity",
                "params": {"k": 1},
            },
        )
        assert response.status_code == 400

    @pytest.mark.asyncio
    async def test_list_algorithms_includes_k_anonymity(self, client, normal_user_token_headers):
        """GET /algorithms must include k_anonymity after strategy registration."""
        response = await client.get(
            "/api/v1/anonymization/algorithms",
            headers=normal_user_token_headers,
        )
        assert response.status_code == 200
        names = [a["name"] for a in response.json()]
        assert "k_anonymity" in names


class TestKAnonymityTaskRouting:
    def test_eager_path_numeric_range_generalisation(self, tmp_path):
        """
        _apply_masking_eager must apply k-anonymity correctly on a real CSV.
        QI columns are (city, age), name is a sensitive attribute, NOT a QI.
        SP/30 appears twice → kept. RJ/45 appears once → suppressed.
        The name column must be untouched because it is not in the QI list.
        """
        csv = tmp_path / "test.csv"
        csv.write_text("name,city,age\nAlice,SP,30\nBob,SP,30\nCarol,RJ,45\n")

        strategy = KAnonymityMasking(k=2)
        df = pl.read_csv(csv, infer_schema=False)
        output_path = _apply_masking_eager(df, ["city", "age"], strategy)

        result = pl.read_parquet(output_path)

        assert len(result) == 3

        # name is not a QI → must be preserved
        assert result["name"].to_list() == ["Alice", "Bob", "Carol"]

        # All city and age values must be valid labels
        # (single value or range/pipe-set), never empty
        for val in result["city"].to_list():
            assert len(val) > 0
        for val in result["age"].to_list():
            assert len(val) > 0

    def test_eager_path_k2_guarantees_partition_size(self, tmp_path):
        """
        With k=2, each (city, age) group in the output must have >= 2 rows.
        """
        csv = tmp_path / "test.csv"
        csv.write_text("name,city,age\nAlice,SP,30\nBob,SP,30\nCarol,RJ,40\nDave,RJ,40\n")

        strategy = KAnonymityMasking(k=2)
        df = pl.read_csv(csv, infer_schema=False)
        output_path = _apply_masking_eager(df, ["city", "age"], strategy)
        result = pl.read_parquet(output_path)

        counts = result.group_by(["city", "age"]).len().get_column("len").to_list()
        assert all(c >= 2 for c in counts)

    def test_streaming_path_still_works_for_column_strategy(self, tmp_path):
        """
        Proportional masking must still go through _apply_masking_columnwise
        and produce correct output (regression guard).
        """
        csv = tmp_path / "test.csv"
        csv.write_text("email\ntest@example.com\n")

        config = MaskingConfig(method="proportional", params={"alpha": 0.5})
        df = pl.read_csv(csv, infer_schema=False)
        output_path = _apply_masking_columnwise(df, ["email"], config)

        result = pl.read_parquet(output_path)
        assert result["email"][0] != "test@example.com"
        assert "*" in result["email"][0]

    def test_no_rows_are_lost(self):
        df = pl.DataFrame(
            {
                "idade": [20, 30, None, 40, 50],
                "cidade": ["A", "B", None, "A", "C"],
                "id": [1, 2, 3, 4, 5],
            }
        )

        result = KAnonymityMasking(k=2).apply_dataframe(df, ["idade", "cidade"])

        assert sorted(result["id"].to_list()) == [1, 2, 3, 4, 5]

    def test_try_other_columns_when_best_split_fails(self):
        df = pl.DataFrame(
            {
                "idade": [20, 20, 20, 20, 20, 100],
                "cidade": ["A", "A", "B", "B", "C", "C"],
            }
        )

        result = KAnonymityMasking(k=2).apply_dataframe(df, ["idade", "cidade"])

        assert len(result) == len(df)

    def test_all_null_numeric_column(self):
        df = pl.DataFrame(
            {
                "idade": [None, None, None, None],
            }
        )

        result = KAnonymityMasking(k=2).apply_dataframe(df, ["idade"])

        assert len(result) == 4

    def test_partition_stops_when_size_is_less_than_2k(self):
        df = pl.DataFrame(
            {
                "idade": [20, 30, 40],
            }
        )

        result = KAnonymityMasking(k=2).apply_dataframe(df, ["idade"])

        assert len(result) == 3

    def test_every_equivalence_class_has_at_least_k_records(self):
        df = pl.DataFrame(
            {
                "idade": [20, 21, 22, 23, 50, 51, 52, 53],
            }
        )

        k = 2

        result = KAnonymityMasking(k=k).apply_dataframe(df, ["idade"])

        counts = result.group_by("idade").len().to_dicts()

        assert all(row["len"] >= k for row in counts)

    def test_categorical_nulls_are_generalised(self):
        df = pl.DataFrame(
            {
                "cidade": ["Fortaleza", None, "Caucaia", None],
            }
        )

        result = KAnonymityMasking(k=2).apply_dataframe(df, ["cidade"])

        assert len(result) == 4

    def test_numeric_nulls_are_preserved(self):
        df = pl.DataFrame(
            {
                "idade": [20, None, 30, None],
            }
        )

        result = KAnonymityMasking(k=2).apply_dataframe(df, ["idade"])

        assert len(result) == 4

    def test_k_anonymity_preserves_row_count(self):
        df = pl.DataFrame(
            {
                "idade": [20, 30, None, 40],
                "cidade": ["A", "B", "A", None],
            }
        )

        result = KAnonymityMasking(k=2).apply_dataframe(df, ["idade", "cidade"])

        assert len(result) == len(df)


class TestOpenDecryptedSource:
    """
    Tests for _open_decrypted_source: dispatches on FormatReader
    .requires_seekable_source to decide whether to stream the decrypted
    upload directly (CSV) or fully materialize it into a memory-guarded
    BytesIO first (Parquet, which needs random access DecryptedReader can't
    provide).
    """

    @staticmethod
    def _fake_decrypt_stream(f, key):
        yield f.read()

    def test_parquet_source_triggers_memory_guard_when_over_budget(self, tmp_path, monkeypatch):
        monkeypatch.setattr(settings, "POLARS_MAX_MEMORY_MB", 0)
        monkeypatch.setattr("app.tasks.dataset.decrypt_stream", self._fake_decrypt_stream)

        df = pl.DataFrame({"a": list(range(1000))})
        path = tmp_path / "fake.enc"
        buf = io.BytesIO()
        df.write_parquet(buf)
        path.write_bytes(buf.getvalue())

        with (
            pytest.raises(DatasetValidationException, match="too large"),
            _open_decrypted_source(str(path), b"fake-key", Format.PARQUET, dataset_id=1),
        ):
            pass

    def test_csv_source_is_not_subject_to_the_parquet_memory_guard(self, tmp_path, monkeypatch):
        """CSV doesn't need random access, so it must keep streaming directly
        from the decryption pipe -- the memory guard is specific to formats
        with requires_seekable_source=True and must not block CSV uploads
        regardless of size."""
        monkeypatch.setattr(settings, "POLARS_MAX_MEMORY_MB", 0)
        monkeypatch.setattr("app.tasks.dataset.decrypt_stream", self._fake_decrypt_stream)

        path = tmp_path / "fake.enc"
        path.write_bytes(b"a,b\n1,2\n")

        with _open_decrypted_source(str(path), b"fake-key", Format.CSV, dataset_id=1) as reader:
            assert reader.read() == b"a,b\n1,2\n"

    def test_parquet_source_yields_correct_data_when_within_budget(self, tmp_path, monkeypatch):
        monkeypatch.setattr("app.tasks.dataset.decrypt_stream", self._fake_decrypt_stream)

        df = pl.DataFrame({"email": ["a@example.com", "b@example.com"], "name": ["Alice", "Bob"]})
        path = tmp_path / "fake.enc"
        buf = io.BytesIO()
        df.write_parquet(buf)
        path.write_bytes(buf.getvalue())

        with _open_decrypted_source(str(path), b"fake-key", Format.PARQUET, dataset_id=1) as reader:
            result = pl.read_parquet(reader)

        assert result.to_dicts() == df.to_dicts()


class TestValidationHeader:
    @pytest.mark.parametrize(
        ("format", "filename"),
        [(Format.JSON, "input.json"), (Format.XLSX, "input.xlsx"), (Format.SQLITE, "input.sqlite")],
    )
    def test_seekable_formats_validate_from_full_source(self, tmp_path, format, filename):
        """A prefix alone cannot represent JSON arrays, XLSX, or SQLite files."""
        frame = pl.DataFrame({"name": ["x" * 32] * 300, "value": list(range(300))})
        path = tmp_path / filename
        if format == Format.JSON:
            frame.write_json(path)
        elif format == Format.XLSX:
            frame.write_excel(path)
        else:
            with sqlite3.connect(path) as connection:
                connection.execute('CREATE TABLE dataset ("name" TEXT, "value" INTEGER)')
                connection.executemany("INSERT INTO dataset VALUES (?, ?)", frame.rows())

        sniff_buf = io.BytesIO(path.read_bytes()[:4096])
        header = _read_validation_header(str(path), None, format, dataset_id=1, encrypted=False, sniff_buf=sniff_buf)

        assert header.columns == ["name", "value"]
        assert header.height == 1


class TestExtractColumnStats:
    def test_extract_column_stats_metrics(self, tmp_path):
        """
        Ensures Polars correctly extracts numeric min/max, null counts,
        and unique values from a raw Parquet file.
        """
        parquet_path = tmp_path / "test_stats.parquet"
        df = pl.DataFrame({"age": [20, None, 30], "name": ["Alice", "Bob", "Alice"]})
        df.write_parquet(parquet_path)

        stats = _extract_column_stats(str(parquet_path))

        assert len(stats) == 2

        age_stat = next(s for s in stats if s["name"] == "age")
        assert age_stat["null_count"] == 1
        assert age_stat["unique_count"] == 3  # 20, 30, and null
        assert age_stat["min_value"] == 20.0
        assert age_stat["max_value"] == 30.0
        assert "Int" in age_stat["dtype"]

        name_stat = next(s for s in stats if s["name"] == "name")
        assert name_stat["null_count"] == 0
        assert name_stat["unique_count"] == 2  # Alice and Bob
        assert name_stat["min_value"] is None
        assert name_stat["max_value"] is None
        assert "String" in name_stat["dtype"] or "Utf8" in name_stat["dtype"]

    def test_extract_column_stats_empty_schema(self, tmp_path):
        """
        A Parquet with no columns must yield [] instead of crashing on
        .row(0) of an empty collect() result.
        """
        parquet_path = tmp_path / "empty_stats.parquet"
        pl.DataFrame({}).write_parquet(parquet_path)

        assert _extract_column_stats(str(parquet_path)) == []


class TestGuidedAnonymizationEndpoint:
    async def _make_uploaded(self, dataset) -> None:
        """Persist UPLOADED status + canonical path in the real test DB."""
        from app.models.dataset import Dataset

        from .conftest import async_session_test

        async with async_session_test() as session:
            row = await session.get(Dataset, dataset.id)
            row.status = DatasetStatus.UPLOADED
            row.canonical_path = "/tmp/fake.parquet"
            await session.commit()

    @pytest.mark.asyncio
    async def test_submit_guided_anonymization_success(self, client, db_dataset, db_profile, normal_user_token_headers):
        """
        Tests the happy path: dataset is UPLOADED, profile exists in DB, and task is dispatched.
        """
        with (
            patch(
                "app.services.dataset.DatasetService.get_dataset_for_update", new_callable=AsyncMock
            ) as mock_get_dataset,
            patch(
                "app.services.anonymization.AnonymizationService._dispatch_standalone_anonymization"
            ) as mock_dispatch,
        ):
            # Force the correct status
            db_dataset.status = DatasetStatus.UPLOADED
            db_dataset.canonical_path = "/tmp/fake.parquet"
            mock_get_dataset.return_value = db_dataset

            # Use the real profile ID created by the db_profile fixture in SQLite
            response = await client.post(
                f"/api/v1/anonymization/{db_dataset.id}/anonymize-with-profile",
                headers=normal_user_token_headers,
                json={"columns": ["email", "age"], "profile_id": db_profile.id},
            )

            assert response.status_code == 200
            assert set(response.json()) == {"status", "task_id", "message"}

            mock_dispatch.assert_called_once()
            kwargs = mock_dispatch.call_args.kwargs
            assert kwargs["method"] == "differential_privacy"
            assert kwargs["params"] == {"epsilon": 1.0}
            assert kwargs["columns"] == ["email", "age"]

            task_response = await client.get(f"/api/v1/tasks/{task_id}", headers=normal_user_token_headers)
            assert task_response.status_code == 200
            assert task_response.json()["timing"]["phases"]["validation_parsing"]["outcome"] == "success"

    @pytest.mark.asyncio
    async def test_submit_guided_anonymization_invalid_status(
        self, client, db_dataset, db_profile, normal_user_token_headers
    ):
        """
        Ensures the API blocks guided anonymization if step 1 (upload) is not complete.
        """
        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/anonymize-with-profile",
            headers=normal_user_token_headers,
            json={"columns": ["email"], "profile_id": db_profile.id},
        )

        assert response.status_code == 400
        assert "UPLOADED" in response.text

    @pytest.mark.asyncio
    async def test_submit_guided_anonymization_rejects_non_owner(self, client, db_dataset, db_profile, setup_db):
        """
        get_dataset_for_update must reject a user who does not own the dataset
        (previously get_dataset allowed any authenticated user to queue work).
        """
        from app.core.security import create_access_token, get_password_hash
        from app.models.user import User, UserRole, UserStatus

        from .conftest import async_session_test

        async with async_session_test() as session:
            other = User(
                email="other@example.com",
                first_name="Other",
                last_name="User",
                hashed_password=get_password_hash("password123"),
                security_question="q?",
                hashed_security_answer=get_password_hash("a"),
                status=UserStatus.ACTIVE,
                role=UserRole.CLIENT,
            )
            session.add(other)
            await session.commit()
            await session.refresh(other)
            other_id = other.id

        await self._make_uploaded(db_dataset)
        headers = {"Authorization": f"Bearer {create_access_token(subject=str(other_id), role=UserRole.CLIENT.value)}"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/anonymize-with-profile",
            headers=headers,
            json={"columns": ["email"], "profile_id": db_profile.id},
        )

        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_submit_guided_anonymization_rejects_missing_canonical_path(
        self, client, db_dataset, db_profile, normal_user_token_headers
    ):
        """
        canonical_path is nullable: the request must fail cleanly instead of
        crashing on os.path.exists(None).
        """
        from app.models.dataset import Dataset

        from .conftest import async_session_test

        async with async_session_test() as session:
            row = await session.get(Dataset, db_dataset.id)
            row.status = DatasetStatus.UPLOADED
            row.canonical_path = None
            await session.commit()

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/anonymize-with-profile",
            headers=normal_user_token_headers,
            json={"columns": ["email"], "profile_id": db_profile.id},
        )

        assert response.status_code == 400
        assert "no raw file" in response.text

    @pytest.mark.asyncio
    async def test_submit_guided_anonymization_rejects_inactive_profile(
        self, client, db_dataset, db_profile, normal_user_token_headers
    ):
        """
        Only active built-in profiles may drive guided anonymization.
        """
        from app.models.privacy_profile import PrivacyProfile

        from .conftest import async_session_test

        await self._make_uploaded(db_dataset)
        async with async_session_test() as session:
            row = await session.get(PrivacyProfile, db_profile.id)
            row.is_active = False
            await session.commit()

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/anonymize-with-profile",
            headers=normal_user_token_headers,
            json={"columns": ["email"], "profile_id": db_profile.id},
        )

        assert response.status_code == 400
        assert "built-in" in response.text

    @pytest.mark.asyncio
    async def test_submit_guided_anonymization_rejects_custom_profile(
        self, client, db_dataset, db_profile, normal_user_token_headers
    ):
        """
        User-created (non-builtin) profiles are out of scope for this route.
        """
        from app.models.privacy_profile import PrivacyProfile

        from .conftest import async_session_test

        await self._make_uploaded(db_dataset)
        async with async_session_test() as session:
            row = await session.get(PrivacyProfile, db_profile.id)
            row.is_builtin = False
            await session.commit()

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/anonymize-with-profile",
            headers=normal_user_token_headers,
            json={"columns": ["email"], "profile_id": db_profile.id},
        )

        assert response.status_code == 400
        assert "built-in" in response.text

    @pytest.mark.asyncio
    async def test_submit_guided_anonymization_rejects_invalid_profile_params(
        self, client, db_dataset, db_profile, normal_user_token_headers
    ):
        """
        validate_config must run before a task is persisted: an out-of-range
        epsilon in the profile's strategy_params is rejected with 400.
        """
        from app.models.privacy_profile import PrivacyProfile

        from .conftest import async_session_test

        await self._make_uploaded(db_dataset)
        async with async_session_test() as session:
            row = await session.get(PrivacyProfile, db_profile.id)
            row.strategy_params = {"epsilon": -1.0}
            await session.commit()

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/anonymize-with-profile",
            headers=normal_user_token_headers,
            json={"columns": ["email"], "profile_id": db_profile.id},
        )

        assert response.status_code == 400
        assert "Invalid params" in response.text
