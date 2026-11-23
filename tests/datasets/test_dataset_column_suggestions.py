"""
Tests for the column suggestions endpoint.
"""

import pytest
from httpx import AsyncClient

from app.core.config import settings
from app.core.exceptions import (
    ConflictException,
    EntityNotFoundException,
    PermissionDeniedException,
)
from app.core.security import create_access_token, get_password_hash
from app.models.dataset import Dataset, DatasetStatus
from app.models.user import User, UserRole, UserStatus
from app.schemas.dataset.request import ColumnSuggestionInput
from app.services.column_suggestion import MOCK_ANONYMIZE_COUNT, ColumnSuggestionPredictor
from tests.conftest import async_session_test, make_dataset_service

COLUMNS = ["cpf", "nome", "email", "idade", "cidade"]
COLUMN_INPUTS = [ColumnSuggestionInput(column_name=c, column_description=f"desc {c}") for c in COLUMNS]


@pytest.fixture
async def other_user(setup_db):
    """A second, non-owner user."""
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


def _make_dataset(user_id, status=DatasetStatus.UPLOADED, is_deleted=False):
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
        canonical_path=None,
    )


class TestColumnSuggestionPredictor:
    """Tests for the mocked predictor"""

    def test_flags_only_the_first_columns(self):
        columns = ["a", "b", "c", "d", "e"]

        result = ColumnSuggestionPredictor().predict(columns)

        assert [s.column_name for s in result] == columns
        assert [s.should_anonymize for s in result] == [i < MOCK_ANONYMIZE_COUNT for i in range(len(columns))]

    def test_fewer_columns_than_the_limit(self):
        result = ColumnSuggestionPredictor().predict(["only"])

        assert [(s.column_name, s.should_anonymize) for s in result] == [("only", True)]


class TestColumnSuggestionsService:
    """Tests for column suggestions in the service layer"""

    @pytest.mark.asyncio
    async def test_success(self, test_user):
        """Test: Suggestions reflect the columns sent in the request"""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id)
            session.add(dataset)
            await session.commit()

            result = await make_dataset_service(session).get_column_suggestions(dataset.id, test_user, COLUMN_INPUTS)

            assert [s.column_name for s in result] == COLUMNS
            assert [s.should_anonymize for s in result] == [i < MOCK_ANONYMIZE_COUNT for i in range(len(COLUMNS))]

    @pytest.mark.asyncio
    async def test_dataset_not_found(self, test_user):
        async with async_session_test() as session:
            with pytest.raises(EntityNotFoundException):
                await make_dataset_service(session).get_column_suggestions(99999, test_user, COLUMN_INPUTS)

    @pytest.mark.asyncio
    async def test_dataset_deleted(self, test_user):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, is_deleted=True)
            session.add(dataset)
            await session.commit()

            with pytest.raises(EntityNotFoundException):
                await make_dataset_service(session).get_column_suggestions(dataset.id, test_user, COLUMN_INPUTS)

    @pytest.mark.asyncio
    async def test_not_the_owner(self, test_user, other_user):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id)
            session.add(dataset)
            await session.commit()

            with pytest.raises(PermissionDeniedException):
                await make_dataset_service(session).get_column_suggestions(dataset.id, other_user, COLUMN_INPUTS)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "message"),
        [
            (DatasetStatus.PROCESSING, "still being processed"),
            (DatasetStatus.PROCESSED, "already been anonymized"),
        ],
    )
    async def test_conflict_statuses(self, test_user, status, message):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, status=status)
            session.add(dataset)
            await session.commit()

            with pytest.raises(ConflictException) as exc:
                await make_dataset_service(session).get_column_suggestions(dataset.id, test_user, COLUMN_INPUTS)

            assert message in str(exc.value)


class TestColumnSuggestionsAPI:
    """Tests for the column suggestions endpoint"""

    def _body(self):
        return {"columns": [{"column_name": c, "column_description": f"desc {c}"} for c in COLUMNS]}

    @pytest.mark.asyncio
    async def test_success(self, client: AsyncClient, normal_user_token_headers, test_user):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id)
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
            {"column_name": name, "should_anonymize": i < MOCK_ANONYMIZE_COUNT} for i, name in enumerate(COLUMNS)
        ]

    @pytest.mark.asyncio
    async def test_unauthenticated(self, client: AsyncClient, test_user):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id)
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.post(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/column-suggestions",
            json=self._body(),
        )

        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_not_the_owner(self, client: AsyncClient, test_user, other_user):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id)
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
    async def test_not_found(self, client: AsyncClient, normal_user_token_headers):
        response = await client.post(
            f"{settings.API_V1_STR}/datasets/99999/column-suggestions",
            headers=normal_user_token_headers,
            json=self._body(),
        )

        assert response.status_code == 404

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [DatasetStatus.PROCESSING, DatasetStatus.PROCESSED])
    async def test_conflict_statuses(self, client: AsyncClient, normal_user_token_headers, test_user, status):
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, status=status)
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.post(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/column-suggestions",
            headers=normal_user_token_headers,
            json=self._body(),
        )

        assert response.status_code == 409
