import pytest
from .conftest import async_session_test
from app.api.v1.dependencies.repositories import get_dataset_repository
from app.api.v1.dependencies.services import get_dataset_service
from app.repositories.dataset import DatasetRepository
from app.services.dataset import DatasetService
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.database import get_db

@pytest.mark.asyncio
async def test_get_dataset_repository_returns_instance():
    async with async_session_test() as session:
        repo = get_dataset_repository(session)
    
    assert isinstance(repo, DatasetRepository)

@pytest.mark.asyncio
async def test_get_dataset_service_returns_instance():
    async with async_session_test() as session:
        repo = get_dataset_repository(session)
        service = get_dataset_service(repo)

    assert isinstance(service, DatasetService)


@pytest.mark.asyncio
async def test_get_db_yields_async_session():
    gen = get_db()
    session = await gen.__anext__()

    assert isinstance(session, AsyncSession)

    await gen.aclose()
