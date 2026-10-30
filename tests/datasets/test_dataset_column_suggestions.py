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
from app.services.column_suggestion import MOCK_ANONYMIZE_COUNT, ColumnSuggestionPredictor
from tests.conftest import async_session_test, make_dataset_service

COLUMNS = ["cpf", "nome", "email", "idade", "cidade"]


@pytest.fixture
def suggestions_parquet_path(tmp_path):
    """5 columns, more than MOCK_ANONYMIZE_COUNT, so flagged and unflagged columns both appear."""
    df = pl.DataFrame({name: ["a", "b"] for name in COLUMNS})
    path = tmp_path / "suggestions_sample.parquet"
    df.write_parquet(path)
    return str(path)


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


class TestColumnSuggestionPredictor:
    """Tests for the mocked predictor"""

    def test_flags_only_the_first_columns(self):
        """Test: Only the first MOCK_ANONYMIZE_COUNT columns are flagged, in the original order"""
        columns = ["a", "b", "c", "d", "e"]

        result = ColumnSuggestionPredictor().predict(columns)

        assert [s.column_name for s in result] == columns
        assert [s.should_anonymize for s in result] == [i < MOCK_ANONYMIZE_COUNT for i in range(len(columns))]

    def test_fewer_columns_than_the_limit(self):
        """Test: A dataset with fewer columns than the limit has all of them flagged"""
        result = ColumnSuggestionPredictor().predict(["only"])

        assert [(s.column_name, s.should_anonymize) for s in result] == [("only", True)]


class TestColumnSuggestionsService:
    """Tests for column suggestions in the service layer"""

    @pytest.mark.asyncio
    async def test_success(self, test_user, suggestions_parquet_path):
        """Test: Suggestions for an UPLOADED dataset list every column"""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=suggestions_parquet_path)
            session.add(dataset)
            await session.commit()

            result = await make_dataset_service(session).get_column_suggestions(dataset.id, test_user)

            assert [s.column_name for s in result] == COLUMNS
            assert [s.should_anonymize for s in result] == [i < MOCK_ANONYMIZE_COUNT for i in range(len(COLUMNS))]

    @pytest.mark.asyncio
    async def test_dataset_not_found(self, test_user):
        """Test: 404 when dataset doesn't exist"""
        async with async_session_test() as session:
            with pytest.raises(EntityNotFoundException):
                await make_dataset_service(session).get_column_suggestions(99999, test_user)

    @pytest.mark.asyncio
    async def test_dataset_deleted(self, test_user, suggestions_parquet_path):
        """Test: A soft-deleted dataset is treated as not found"""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=suggestions_parquet_path, is_deleted=True)
            session.add(dataset)
            await session.commit()

            with pytest.raises(EntityNotFoundException):
                await make_dataset_service(session).get_column_suggestions(dataset.id, test_user)

    @pytest.mark.asyncio
    async def test_not_the_owner(self, test_user, other_user, suggestions_parquet_path):
        """Test: Only the dataset creator can get suggestions"""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=suggestions_parquet_path)
            session.add(dataset)
            await session.commit()

            with pytest.raises(PermissionDeniedException):
                await make_dataset_service(session).get_column_suggestions(dataset.id, other_user)

    @pytest.mark.asyncio
    async def test_no_file_assigned(self, test_user):
        """Test: 400 when the dataset has no file"""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, status=DatasetStatus.METADATA_ONLY)
            session.add(dataset)
            await session.commit()

            with pytest.raises(DatasetValidationException) as exc:
                await make_dataset_service(session).get_column_suggestions(dataset.id, test_user)

            assert "no file assigned" in str(exc.value)

    @pytest.mark.asyncio
    async def test_file_missing_on_disk(self, test_user):
        """Test: 400 when the file path doesn't exist on disk"""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path="/nonexistent/path/to/file.parquet")
            session.add(dataset)
            await session.commit()

            with pytest.raises(DatasetValidationException) as exc:
                await make_dataset_service(session).get_column_suggestions(dataset.id, test_user)

            assert "no longer available" in str(exc.value)

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "message"),
        [
            (DatasetStatus.PROCESSING, "still being processed"),
            (DatasetStatus.PROCESSED, "already been anonymized"),
        ],
    )
    async def test_conflict_statuses(self, test_user, suggestions_parquet_path, status, message):
        """Test: 409 while processing and once the dataset is already anonymized"""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, status=status, canonical_path=suggestions_parquet_path)
            session.add(dataset)
            await session.commit()

            with pytest.raises(ConflictException) as exc:
                await make_dataset_service(session).get_column_suggestions(dataset.id, test_user)

            assert message in str(exc.value)


class TestColumnSuggestionsAPI:
    """Tests for the column suggestions endpoint"""

    @pytest.mark.asyncio
    async def test_success(self, client: AsyncClient, normal_user_token_headers, test_user, suggestions_parquet_path):
        """Test: GET /datasets/{id}/column-suggestions - returns the contract's list of objects"""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=suggestions_parquet_path)
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/column-suggestions", headers=normal_user_token_headers
        )

        assert response.status_code == 200
        assert response.json() == [
            {"column_name": name, "should_anonymize": i < MOCK_ANONYMIZE_COUNT} for i, name in enumerate(COLUMNS)
        ]

    @pytest.mark.asyncio
    async def test_unauthenticated(self, client: AsyncClient, test_user, suggestions_parquet_path):
        """Test: GET /datasets/{id}/column-suggestions - requires authentication"""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=suggestions_parquet_path)
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(f"{settings.API_V1_STR}/datasets/{dataset_id}/column-suggestions")

        assert response.status_code == 401

    @pytest.mark.asyncio
    async def test_not_the_owner(self, client: AsyncClient, test_user, other_user, suggestions_parquet_path):
        """Test: GET /datasets/{id}/column-suggestions - 403 for a user who isn't the creator"""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, canonical_path=suggestions_parquet_path)
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        token = create_access_token(subject=str(other_user.id), role=other_user.role.value)
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/column-suggestions",
            headers={"Authorization": f"Bearer {token}"},
        )

        assert response.status_code == 403

    @pytest.mark.asyncio
    async def test_not_found(self, client: AsyncClient, normal_user_token_headers):
        """Test: GET /datasets/{id}/column-suggestions - dataset not found"""
        response = await client.get(
            f"{settings.API_V1_STR}/datasets/99999/column-suggestions", headers=normal_user_token_headers
        )

        assert response.status_code == 404

    @pytest.mark.asyncio
    async def test_no_file_assigned(self, client: AsyncClient, normal_user_token_headers, test_user):
        """Test: GET /datasets/{id}/column-suggestions - 400 for a dataset without a file"""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, status=DatasetStatus.METADATA_ONLY)
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/column-suggestions", headers=normal_user_token_headers
        )

        assert response.status_code == 400

    @pytest.mark.asyncio
    @pytest.mark.parametrize("status", [DatasetStatus.PROCESSING, DatasetStatus.PROCESSED])
    async def test_conflict_statuses(
        self, client: AsyncClient, normal_user_token_headers, test_user, suggestions_parquet_path, status
    ):
        """Test: GET /datasets/{id}/column-suggestions - 409 while processing and once anonymized"""
        async with async_session_test() as session:
            dataset = _make_dataset(test_user.id, status=status, canonical_path=suggestions_parquet_path)
            session.add(dataset)
            await session.commit()
            dataset_id = dataset.id

        response = await client.get(
            f"{settings.API_V1_STR}/datasets/{dataset_id}/column-suggestions", headers=normal_user_token_headers
        )

        assert response.status_code == 409
