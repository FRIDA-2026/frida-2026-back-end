import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.dataset import Dataset, Owner
from app.repositories.dataset import DatasetRepository
from app.schemas.pagination import QueryOptions
from tests.conftest import async_session_test


@pytest.fixture
async def db_session():
    async with async_session_test() as session:
        yield session
        await session.rollback()


@pytest.mark.asyncio
async def test_repository_list_datasets_uniqueness(db_session: AsyncSession, test_user):
    repo = DatasetRepository(db_session)

    dataset = Dataset(
        title="Unique Study",
        abstract="Short abstract",
        description="Full description",
        keywords=["test", "repo", "sqlalchemy"],
        keywords_number=3,
        owners_number=2,
        uploaded_by_user_id=test_user.id,
        owners=[Owner(first_name="Alice", last_name="Silva"), Owner(first_name="Bob", last_name="Junior")],
    )
    db_session.add(dataset)
    await db_session.commit()

    options = QueryOptions(limit=10, offset=0)
    total, items = await repo.list(options)

    assert total == 1
    assert len(items) == 1
    assert len(items[0].owners) == 2


@pytest.mark.asyncio
async def test_repository_get_by_id_active_only(db_session: AsyncSession, test_user):
    repo = DatasetRepository(db_session)
    dataset = Dataset(
        title="Ghost",
        abstract="...",
        description="...",
        keywords=["a", "b", "c"],
        keywords_number=3,
        owners_number=0,
        uploaded_by_user_id=test_user.id,
        is_deleted=True,
    )
    db_session.add(dataset)
    await db_session.commit()

    result = await repo.get_by_id(dataset.id)
    assert result is None
