import json

import httpx
import polars as pl
import pytest

from app.core.exceptions import DatasetValidationException, InternalServerException
from app.services.column_suggestion import ColumnSuggestionPredictor


@pytest.fixture
def setup_db():
    """Predictor tests use a Parquet file and an HTTP transport, with no database."""


@pytest.fixture
def sample_parquet(tmp_path):
    path = tmp_path / "sample.parquet"
    pl.DataFrame(
        {
            "cpf_cliente": [12345678901, None],
            "nome_completo": ["Pessoa Exemplo", None],
            "idade": [18, 42],
            "nome_produto": ["Produto A", "Produto B"],
        }
    ).write_parquet(path)
    return str(path)


@pytest.fixture
def mock_laya(monkeypatch):
    def install(client):
        async def get_client():
            return client

        monkeypatch.setattr("app.services.column_suggestion.http_client.get_client", get_client)

    return install


def test_features_match_laya_training():
    frame = pl.DataFrame({"cpf_cliente": [12345678901, None], "nome_completo": ["Pessoa Exemplo", None]})
    cpf = ColumnSuggestionPredictor._compute_column_features(frame, "cpf_cliente", "")
    name = ColumnSuggestionPredictor._compute_column_features(frame, "nome_completo", "")

    assert cpf["data_type"] == "integer"
    assert cpf["semantic_type"] == name["semantic_type"] == "identifier"
    assert cpf["detectors"]["cpf"]
    assert name["detectors"]["person_name"]
    assert cpf["null_percentage"] == 50.0
    assert cpf["cardinality"] == cpf["uniqueness_ratio"] == 1
    assert set(cpf["quantiles"]) == {"min", "p25", "p50", "p75", "max", "mean", "std"}
    assert name["quantiles"] is None


@pytest.mark.parametrize(
    ("decisions", "expected"),
    [
        ([{"column_name": "idade", "should_anonymize": False, "route": "review"}], True),
        ([{"column_name": "idade", "should_anonymize": False, "abstain": True}], True),
        ([{"column_name": "idade", "should_anonymize": False, "unbound": True}], True),
        ([{"column_name": "idade", "should_anonymize": False}], False),
        ([{"column_name": "idade", "should_anonymize": True}], True),
        ([{"column_name": "idade", "should_anonymize": "false"}], None),
        ([{"column_name": "idade"}], None),
        ([{"column_name": "outra", "should_anonymize": True}], None),
        ([{"column_name": "idade", "should_anonymize": True}] * 2, None),
        ([], None),
    ],
)
async def test_laya_decision_handling(mock_laya, sample_parquet, decisions, expected):
    transport = httpx.MockTransport(lambda _: httpx.Response(200, json={"columns_decisions": decisions}))
    async with httpx.AsyncClient(transport=transport) as client:
        mock_laya(client)
        predictor = ColumnSuggestionPredictor()
        if expected is None:
            with pytest.raises(InternalServerException):
                await predictor.predict(1, "Dataset", [("idade", "")], sample_parquet)
        else:
            result = await predictor.predict(1, "Dataset", [("idade", "")], sample_parquet)
            assert result[0].should_anonymize is expected


@pytest.mark.asyncio
async def test_request_contract_and_identifier_policy(mock_laya, sample_parquet):
    columns = [("cpf_cliente", ""), ("nome_completo", ""), ("nome_produto", "Nome de produto")]

    def respond(request):
        assert request.method == "POST"
        assert request.url == "http://laya.test/v1/anonymization/evaluate-dataset"
        assert request.headers["x-api-key"] == "test-key"
        payload = json.loads(request.content)
        assert (payload["dataset_id"], payload["dataset_name"]) == ("42", "Dataset")
        assert (payload["num_rows"], payload["num_cols"]) == (2, 4)
        assert payload["threshold"] == 0.5
        assert payload["drop_semantic_type"] is False
        assert [(col["name"], col["description"]) for col in payload["columns"]] == columns
        return httpx.Response(
            200,
            json={
                "columns_decisions": [{"column_name": name, "should_anonymize": False} for name, _ in reversed(columns)]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        mock_laya(client)
        predictor = ColumnSuggestionPredictor(base_url="http://laya.test/", api_key="test-key")
        result = await predictor.predict(42, "Dataset", columns, sample_parquet)
    assert [(decision.column_name, decision.should_anonymize) for decision in result] == [
        ("cpf_cliente", True),
        ("nome_completo", True),
        ("nome_produto", False),
    ]


@pytest.mark.parametrize("columns", [[("ausente", "")], [("idade", ""), ("idade", "")]])
@pytest.mark.asyncio
async def test_invalid_columns_are_rejected_before_http(mock_laya, sample_parquet, columns):
    def respond(request):
        pytest.fail(f"Unexpected Laya request: {request.url}")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        mock_laya(client)
        with pytest.raises(DatasetValidationException):
            await ColumnSuggestionPredictor().predict(1, "Dataset", columns, sample_parquet)


@pytest.mark.parametrize("failure", ["timeout", "unavailable", "invalid_json"])
@pytest.mark.asyncio
async def test_engine_failures(mock_laya, sample_parquet, failure):
    def respond(request):
        if failure == "timeout":
            raise httpx.ReadTimeout("test timeout", request=request)
        if failure == "unavailable":
            return httpx.Response(503)
        return httpx.Response(200, text="not JSON")

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        mock_laya(client)
        with pytest.raises(InternalServerException):
            await ColumnSuggestionPredictor().predict(1, "Dataset", [("idade", "")], sample_parquet)


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        ([], (0, 0.0, 0.0)),
        ([None, None], (0, 0.0, 100.0)),
        ([1.0, 1.0, None], (1, 0.5, 100 / 3)),
    ],
)
def test_empty_and_duplicate_values(values, expected):
    frame = pl.DataFrame({"medida": values}, schema={"medida": pl.Float64})
    result = ColumnSuggestionPredictor._compute_column_features(frame, "medida", "")
    assert (result["cardinality"], result["uniqueness_ratio"], result["null_percentage"]) == pytest.approx(expected)
    if not result["cardinality"]:
        assert result["quantiles"] is None
