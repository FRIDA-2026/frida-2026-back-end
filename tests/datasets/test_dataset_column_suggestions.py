"""
Tests for the column suggestions endpoint.
"""

import polars as pl
import pytest
from httpx import AsyncClient

from app.core.config import settings
from app.core.exceptions import (
    ConflictException,
    DatasetValidationException,
    EntityNotFoundException,
    PermissionDeniedException,
)
from app.core.security import create_access_token, get_password_hash
from app.models.dataset import Dataset, DatasetStatus
from app.models.user import User, UserRole, UserStatus
from app.schemas.dataset.request import ColumnSuggestionInput
from tests.conftest import async_session_test, make_dataset_service

COLUMNS = ["cpf", "nome", "idade"]


@pytest.fixture
def sample_parquet(tmp_path):
    """A real parquet with plausible data so features can be computed."""
    df = pl.DataFrame(
        {
            "cpf": ["123.456.789-00", "987.654.321-00", "111.222.333-44"],
            "nome": ["Ana Silva", "Bruno Costa", "Carla Souza"],
            "idade": [25, 40, 33],
        }
    )
    path = tmp_path / "sample.parquet"
    df.write_parquet(path)
    return str(path)


@pytest.fixture
async def other_user(setup_db):
    async with async_session_test() as session:
        user = User(
            email="other@example.com",
            first_name="Other",
            middle_name="User",
            last_name="Souza",
            hashed_password=get_password_hash("password123"),
            security_question="What's your pet name?",
            hashed_security_answer=get_password_hash("Rex"),
            status=UserStatus.ACTIVE,
            role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


def _make_dataset(user_id, status=DatasetStatus.UPLOADED, canonical_path=None, is_deleted=False):
    return Dataset(
        title="Suggestions Dataset",
        abstract="Abstract.",
        description="Desc",
        keywords=["a", "b", "c"],
        keywords_number=3,
        owners_number=0,
        uploaded_by_user_id=user_id,
        is_deleted=is_deleted,
        status=status.value,
        canonical_path=canonical_path,
    )


def _column_inputs():
    return [
        ColumnSuggestionInput(column_name="cpf", column_description="CPF do cliente"),
        ColumnSuggestionInput(column_name="nome", column_description="Nome completo"),
        ColumnSuggestionInput(column_name="idade", column_description="Idade em anos"),
    ]


@pytest.fixture
async def fake_laya(monkeypatch):
    """Intercept the HTTP call to Laya, but let the real feature computation run."""
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        # Sanity-check the backend built the right payload
        import json

        body = json.loads(request.read())
        assert body["num_rows"] == 3
        assert body["num_cols"] == 3
        for col in body["columns"]:
            assert "name" in col and "description" in col
            assert "detectors" in col
            assert set(col["detectors"].keys()) == {
                "cpf",
                "cnpj",
                "cep",
                "email",
                "phone",
                "ssn",
                "zipcode",
                "date",
                "person_name",
                "location",
            }
        return httpx.Response(
            200,
            json={
                "columns_decisions": [{"column_name": c["name"], "should_anonymize": False} for c in body["columns"]]
            },
        )

    transport = httpx.MockTransport(handler)
    async with httpx.AsyncClient(transport=transport) as client:

        async def get_client():
            return client

        monkeypatch.setattr("app.services.column_suggestion.http_client.get_client", get_client)
        yield


class TestColumnSuggestionsService:
    @pytest.mark.asyncio
    async def test_success(self, test_user, sample_parquet, fake_laya):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=sample_parquet)
            session.add(dataset)
            await session.commit()

            result = await make_dataset_service(session).get_column_suggestions(dataset.id, test_user, _column_inputs())

            assert [s.column_name for s in result] == COLUMNS
            assert [s.should_anonymize for s in result] == [True, True, False]

    @pytest.mark.asyncio
    async def test_dataset_not_found(self, test_user, fake_laya):
        async with async_session_test() as session:
            with pytest.raises(EntityNotFoundException):
                await make_dataset_service(session).get_column_suggestions(99999, test_user, _column_inputs())

    @pytest.mark.asyncio
    async def test_dataset_deleted(self, test_user, sample_parquet, fake_laya):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=sample_parquet, is_deleted=True)
            session.add(dataset)
            await session.commit()

            with pytest.raises(EntityNotFoundException):
                await make_dataset_service(session).get_column_suggestions(dataset.id, test_user, _column_inputs())

    @pytest.mark.asyncio
    async def test_not_the_owner(self, test_user, other_user, sample_parquet, fake_laya):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=sample_parquet)
            session.add(dataset)
            await session.commit()

            with pytest.raises(PermissionDeniedException):
                await make_dataset_service(session).get_column_suggestions(dataset.id, other_user, _column_inputs())

    @pytest.mark.asyncio
    async def test_no_file_assigned(self, test_user, fake_laya):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, status=DatasetStatus.METADATA_ONLY)
            session.add(dataset)
            await session.commit()

            with pytest.raises(DatasetValidationException) as exc:
                await make_dataset_service(session).get_column_suggestions(dataset.id, test_user, _column_inputs())

            assert "upload the file first" in str(exc.value).lower()

    @pytest.mark.asyncio
    async def test_file_missing_on_disk(self, test_user, fake_laya):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path="/nonexistent/path.parquet")
            session.add(dataset)
            await session.commit()

            with pytest.raises(DatasetValidationException) as exc:
                await make_dataset_service(session).get_column_suggestions(dataset.id, test_user, _column_inputs())

            assert "no longer available" in str(exc.value).lower()

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [DatasetStatus.PROCESSING, DatasetStatus.PROCESSED])
    async def test_conflict_statuses(self, test_user, sample_parquet, fake_laya, status):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, status=status, canonical_path=sample_parquet)
            session.add(dataset)
            await session.commit()

            with pytest.raises(ConflictException):
                await make_dataset_service(session).get_column_suggestions(dataset.id, test_user, _column_inputs())

    @pytest.mark.asyncio
    async def test_partial_columns(self, test_user, sample_parquet, fake_laya):
        """The front may send only a subset of columns (only those with a description)."""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=sample_parquet)
            session.add(dataset)
            await session.commit()

            partial = [
                ColumnSuggestionInput(column_name="cpf", column_description="CPF do cliente"),
                ColumnSuggestionInput(column_name="nome", column_description="Nome completo"),
            ]
            result = await make_dataset_service(session).get_column_suggestions(dataset.id, test_user, partial)

            assert [s.column_name for s in result] == ["cpf", "nome"]


class TestColumnSuggestionsAPI:
    def _body(self):
        return {
            "columns": [
                {"column_name": "cpf", "column_description": "CPF do cliente"},
                {"column_name": "nome", "column_description": "Nome completo"},
                {"column_name": "idade", "column_description": "Idade em anos"},
            ]
        }

    @pytest.mark.asyncio
    async def test_success(self, client: AsyncClient, normal_user_token_headers, test_user, sample_parquet, fake_laya):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=sample_parquet)
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.post(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/column-suggestions",
            headers=normal_user_token_headers,
            json=self._body(),
        )

        assert response.status_code == 200
        assert response.json() == [
            {"column_name": "cpf", "should_anonymize": True},
            {"column_name": "nome", "should_anonymize": True},
            {"column_name": "idade", "should_anonymize": False},
        ]

    @pytest.mark.asyncio
    async def test_unauthenticated(self, client: AsyncClient, test_user, sample_parquet, fake_laya):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=sample_parquet)
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.post(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/column-suggestions",
            json=self._body(),
        )

        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_not_the_owner(self, client: AsyncClient, test_user, other_user, sample_parquet, fake_laya):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=sample_parquet)
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        token = create_access_token(subject=str(other_user.id), role=other_user.role.value)
        response = await client.post(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/column-suggestions",
            headers={"Authorization": f"Bearer {token}"},
            json=self._body(),
        )

        assert response.status_code == 403

    @pytest.mark.asyncio
    async def test_not_found(self, client: AsyncClient, normal_user_token_headers, fake_laya):
        response = await client.post(
            f"{settings.API_V1_STR}/datasets/99999/column-suggestions",
            headers=normal_user_token_headers,
            json=self._body(),
        )

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_no_file_assigned(self, client: AsyncClient, normal_user_token_headers, test_user, fake_laya):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, status=DatasetStatus.METADATA_ONLY)
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.post(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/column-suggestions",
            headers=normal_user_token_headers,
            json=self._body(),
        )

        assert response.status_code == 400

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [DatasetStatus.PROCESSING, DatasetStatus.PROCESSED])
    async def test_conflict_statuses(
        self, client: AsyncClient, normal_user_token_headers, test_user, sample_parquet, fake_laya, status
    ):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, status=status, canonical_path=sample_parquet)
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.post(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/column-suggestions",
            headers=normal_user_token_headers,
            json=self._body(),
        )

        assert response.status_code == 409
