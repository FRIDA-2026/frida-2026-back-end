import pytest
import os
import glob
from unittest.mock import patch
from app.core.config import settings
import polars as pl
from app.services.strategies.k_anonymity import KAnonymityMasking
from app.services.strategies.base import MaskingRegistry
from app.tasks.dataset import _apply_masking_streaming
from app.schemas.anonymization import MaskingConfig
from app.tasks.dataset import _apply_masking_eager
from app.services.strategies.k_anonymity import KAnonymityParams
from pydantic import ValidationError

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
async def test_submit_anonymization_proportional(
    client, 
    test_user, 
    db_dataset, 
    normal_user_token_headers
):
    with patch("app.core.celery_app.celery_app.send_task") as mock_task:
        mock_task.return_value.id = "mock-task-id-123"
        
        file_content = b"firstname,lastname,email\njoao,silva,joao@test.com"
        files = {"file": ("test.csv", file_content, "text/csv")}
        data = {"columns": "email", "alpha": "0.5"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/proportional",
            headers=normal_user_token_headers,
            files=files,
            data=data
        )

        assert response.status_code == 200
        assert "task_id" in response.json()

@pytest.mark.asyncio
async def test_submit_anonymization_structure_aware(
    client, 
    test_user, 
    db_dataset, 
    normal_user_token_headers
):
    with patch("app.core.celery_app.celery_app.send_task") as mock_task:
        mock_task.return_value.id = "mock-task-id-456"
        
        file_content = b"firstname,lastname,cpf\njoao,silva,12345678900"
        files = {"file": ("test.csv", file_content, "text/csv")}
        data = {"columns": "cpf", "p": "3", "q": "2"}

        response = await client.post(
            f"/api/v1/anonymization/{db_dataset.id}/structure-aware",
            headers=normal_user_token_headers,
            files=files,
            data=data
        )

        assert response.status_code == 200
        data_res = response.json()
        assert "task_id" in data_res

@pytest.mark.asyncio
async def test_list_algorithms(client, normal_user_token_headers):
    response = await client.get(
        "/api/v1/anonymization/algorithms",
        headers=normal_user_token_headers
    )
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
        json={
            "columns": ["email"],
            "algorithm": "proportional",
            "params": {"alpha": 0.8}
        }
    )
    assert response.status_code == 200
    assert response.json()["message"] == "Configuration is valid."

@pytest.mark.asyncio
async def test_validate_config_invalid_params(client, normal_user_token_headers):
    response = await client.post(
        "/api/v1/anonymization/anon/config",
        headers=normal_user_token_headers,
        json={
            "columns": ["email"],
            "algorithm": "proportional",
            "params": {"alpha": 5.0} 
        }
    )
    assert response.status_code == 400
    assert "alpha" in response.json()["error"]["details"][0]["field"]

@pytest.mark.asyncio
async def test_anonymization_unauthorized(client, db_dataset):
    response = await client.post(
        f"/api/v1/anonymization/{db_dataset.id}/proportional"
    )
    assert response.status_code == 401

#
# KAnonymity tests
#
class TestKAnonymityCore:
 
    def _df(self, data: dict) -> pl.DataFrame:
        return pl.DataFrame(data).with_columns(pl.all().cast(pl.Utf8))
 
    def test_suppresses_rare_tuples(self):
        """Tuples appearing fewer than k times must be fully suppressed."""
        df = self._df({
            "city": ["SP", "SP", "RJ"],
            "age":  ["30", "30", "45"],
        })
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])
 
        # SP/30 appears twice, kept
        assert result["city"][0] == "SP"
        assert result["age"][0]  == "30"
        assert result["city"][1] == "SP"
        assert result["age"][1]  == "30"
 
        # RJ/45 appears once, suppressed
        assert result["city"][2] == "*****"
        assert result["age"][2]  == "*****"
 
    def test_preserves_tuples_at_exactly_k(self):
        """A tuple appearing exactly k times must NOT be suppressed."""
        df = self._df({"city": ["SP", "SP"], "age": ["30", "30"]})
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])
 
        assert result["city"].to_list() == ["SP", "SP"]
        assert result["age"].to_list()  == ["30", "30"]
 
    def test_all_rows_suppressed_when_all_unique(self):
        """If every tuple is unique and k>=2, all rows must be suppressed."""
        df = self._df({
            "city": ["SP", "RJ", "BH"],
            "age":  ["30", "40", "50"],
        })
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])
 
        assert result["city"].to_list() == ["*****", "*****", "*****"]
        assert result["age"].to_list()  == ["*****", "*****", "*****"]
 
    def test_no_rows_suppressed_when_all_meet_k(self):
        """If every tuple appears >= k times, nothing is suppressed."""
        df = self._df({
            "city": ["SP", "SP", "RJ", "RJ"],
            "age":  ["30", "30", "40", "40"],
        })
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])
 
        assert "*****" not in result["city"].to_list()
        assert "*****" not in result["age"].to_list()
 
    def test_single_qi_column(self):
        """k-anonymity must work correctly with a single quasi-identifier."""
        df = self._df({"name": ["Alice", "Alice", "Bob"]})
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["name"])
 
        assert result["name"][0] == "Alice"
        assert result["name"][1] == "Alice"
        assert result["name"][2] == "*****"
 
    def test_non_qi_columns_are_untouched(self):
        """Columns not in the QI list must not be modified."""
        df = self._df({
            "city":  ["SP", "SP", "RJ"],
            "age":   ["30", "30", "45"],
            "email": ["a@a.com", "b@b.com", "c@c.com"], 
        })
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])
        assert result["email"].to_list() == ["a@a.com", "b@b.com", "c@c.com"]
 
    def test_suppression_is_fixed_length_not_per_character(self):
        """
        Suppression must replace the entire value with the fixed suppression_value,
        NOT mask character-by-character. This prevents leaking value length.
        """
        df = self._df({
            "name": ["Alice", "Bartholomew"],  
            "city": ["RJ",    "SP"],        
        })
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["name", "city"])
        assert result["name"][0] == result["name"][1] == "*****"
 
    def test_schema_is_preserved(self):
        """Output DataFrame must have the same columns as the input."""
        df = self._df({"city": ["SP", "SP"], "age": ["30", "30"], "salary": ["5000", "6000"]})
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])
 
        assert result.columns == df.columns
 
    def test_no_auxiliary_column_leaked(self):
        """The internal __qi_freq__ column must not appear in the output."""
        df = self._df({"city": ["SP", "SP"], "age": ["30", "30"]})
        result = KAnonymityMasking(k=2).apply_dataframe(df, ["city", "age"])
 
        assert "__qi_freq__" not in result.columns
 
    def test_raises_on_missing_column(self):
        """ValueError must be raised if a requested column does not exist in the DataFrame."""
        df = self._df({"city": ["SP"]})
        with pytest.raises(ValueError, match="columns not found"):
            KAnonymityMasking(k=2).apply_dataframe(df, ["city", "nonexistent"])
 
    def test_k3_requires_three_occurrences(self):
        """With k=3, a tuple appearing only twice must still be suppressed."""
        df = self._df({
            "city": ["SP", "SP", "SP", "RJ", "RJ"],
            "age":  ["30", "30", "30", "40", "40"],
        })
        result = KAnonymityMasking(k=3).apply_dataframe(df, ["city", "age"])
        assert result["city"][0] == "SP"
        assert result["city"][3] == "*****"
        assert result["city"][4] == "*****"
 
class TestKAnonymityRegistry:
 
    def test_registered_under_correct_name(self):
        strategy_cls = MaskingRegistry.get("k_anonymity")
        assert strategy_cls is KAnonymityMasking
 
    def test_listed_in_algorithms(self):
        names = [a["name"] for a in MaskingRegistry.list_all()]
        assert "k_anonymity" in names
 
    def test_metadata_type_is_dataset(self):
        """Frontend uses metadata.type to render the correct UI."""
        assert KAnonymityMasking.metadata["type"] == "dataset"
 
    def test_params_schema_validates_k(self):
        with pytest.raises(ValidationError):
            KAnonymityParams(k=1) 
 
        valid = KAnonymityParams(k=2)
        assert valid.k == 2
 
class TestKAnonymityEndpoint:
 
    @pytest.mark.asyncio
    async def test_submit_k_anonymity_returns_task_id(
        self, client, db_dataset, normal_user_token_headers
    ):
        """POST /{id}/k-anonymity must return 200 with a task_id."""
        with patch("app.services.anonymization.AnonymizationService._dispatch_chain") as mock_chain:
            mock_chain.return_value = "mock-task-k-anon-001"
 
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
        assert body["task_id"] == "mock-task-k-anon-001"
        assert body["status"] == "processing"
 
    @pytest.mark.asyncio
    async def test_submit_k_anonymity_invalid_k(
        self, client, db_dataset, normal_user_token_headers
    ):
        """k=1 must be rejected with 400 before touching the file."""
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
        """Requests without a token must be rejected with 401."""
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
        """GET /algorithms must include k_anonymity after the strategy is registered."""
        response = await client.get(
            "/api/v1/anonymization/algorithms",
            headers=normal_user_token_headers,
        )
        assert response.status_code == 200
        names = [a["name"] for a in response.json()]
        assert "k_anonymity" in names
 
class TestKAnonymityTaskRouting:
 
    def test_eager_path_used_for_dataset_strategy(self, tmp_path):
        """
        _apply_masking_eager must apply k-anonymity correctly on a real CSV.
        QI columns are (city, age), name is a sensitive attribute, NOT a QI.
        SP/30 appears twice → kept. RJ/45 appears once → suppressed.
        The name column must be untouched because it is not in the QI list.
        """
 
        csv = tmp_path / "test.csv"
        csv.write_text("name,city,age\nAlice,SP,30\nBob,SP,30\nCarol,RJ,45\n")
 
        strategy = KAnonymityMasking(k=2)
        output_path = _apply_masking_eager(str(csv), ["city", "age"], strategy)
 
        result = pl.read_csv(output_path)
 
        # city/age for SP/30 rows, kept
        assert result["city"][0] == "SP"
        assert result["age"][0]  == "30"
        assert result["city"][1] == "SP"
        assert result["age"][1]  == "30"
 
        # city/age for RJ/45 row, suppressed
        assert result["city"][2] == "*****"
        assert result["age"][2]  == "*****"
 
        # name is not a QI,  must be untouched in all rows
        assert result["name"][0] == "Alice"
        assert result["name"][1] == "Bob"
        assert result["name"][2] == "Carol"
 
    def test_streaming_path_still_works_for_column_strategy(self, tmp_path):
        """
        Proportional masking must still go through _apply_masking_streaming
        and produce correct output (regression guard).
        """
        csv = tmp_path / "test.csv"
        csv.write_text("email\ntest@example.com\n")
 
        config = MaskingConfig(method="proportional", params={"alpha": 0.5})
        output_path = _apply_masking_streaming(str(csv), ["email"], config)
 
        result = pl.read_csv(output_path)
        assert result["email"][0] != "test@example.com"
        assert "*" in result["email"][0]