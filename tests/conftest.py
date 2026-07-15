import asyncio
import pytest
from typing import AsyncGenerator
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.pool import StaticPool
from app.models.dataset import Dataset
from app.core.security import create_access_token
from app.main import app
from app.core.database import get_db
from app.models.base import BaseModel
from app.models.user import UserRole, User, UserStatus
from app.core.security import get_password_hash
import shutil
from pathlib import Path
from app.repositories.background_task import BackgroundTaskRepository
from app.repositories.dataset import DatasetRepository
from app.services.dataset import DatasetService
from app.core.redis import redis_client

# SQLite database in memory for quick tests
TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

engine_test = create_async_engine(
    TEST_DATABASE_URL, 
    connect_args={"check_same_thread": False},
    poolclass=StaticPool
)
async_session_test = async_sessionmaker(engine_test, expire_on_commit=False)

@pytest.fixture(scope="session")
def event_loop():
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()

@pytest.fixture(scope="function", autouse=True)
async def setup_db():
    async with engine_test.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    yield
    async with engine_test.begin() as conn:
        await conn.run_sync(BaseModel.metadata.drop_all)

async def override_get_db() -> AsyncGenerator[AsyncSession, None]:
    async with async_session_test() as session:
        yield session

def make_dataset_service(session):
    return DatasetService(
        DatasetRepository(session),
        BackgroundTaskRepository(session)
    )

app.dependency_overrides[get_db] = override_get_db

@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient, None]:
    async with AsyncClient(
        transport=ASGITransport(app=app), 
        base_url="http://test"
    ) as ac:
        yield ac

@pytest.fixture(autouse=True)
def cleanup_processed_dir():
    yield
    processed_path = Path(__file__).resolve().parents[1] / ".processed"
    if processed_path.exists() and processed_path.is_dir():
        shutil.rmtree(processed_path)

@pytest.fixture(autouse=True)
def cleanup_certificates_dir():
    yield
    certificates_path = Path(__file__).resolve().parents[1] / ".certificates"
    if certificates_path.exists() and certificates_path.is_dir():
        shutil.rmtree(certificates_path)

@pytest.fixture
async def test_user(setup_db):
    async with async_session_test() as session:
        user = User(
            email="test@example.com",
            first_name="Test",
            middle_name="User",
            last_name="Silva",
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
    
@pytest.fixture
async def db_dataset(test_user):
    async with async_session_test() as session:
        dataset = Dataset(
            title="Initial Dataset",
            abstract="This is a test abstract with enough words.",
            description="Description",
            keywords=["test", "initial", "dataset"],
            keywords_number=3,
            owners_number=0,
            uploaded_by_user_id=test_user.id,
            is_deleted=False
        )
        session.add(dataset)
        await session.commit()
        await session.refresh(dataset)
        return dataset
    
@pytest.fixture
def normal_user_token_headers(test_user):
    token = create_access_token(subject=str(test_user.id), role=test_user.role.value)
    return {"Authorization": f"Bearer {token}"}

@pytest.fixture
def admin_token_headers(admin_user):
    token = create_access_token(subject=str(admin_user.id), role=admin_user.role.value)
    return {"Authorization": f"Bearer {token}"}

class FakeRedis:
    def __init__(self):
        self.storage: dict = {}

    async def get(self, name):
        return self.storage.get(name)

    async def setex(self, name, time, value):

        self.storage[name] = str(value)
        return True

    async def set(self, name, value, ex=None, nx=False):

        if nx and name in self.storage:
            return None  
            
        self.storage[name] = str(value)
        return True 
 
 
@pytest.fixture(autouse=True)
async def mock_redis(monkeypatch):
    fake_redis = FakeRedis()
 
    async def fake_get_client():
        return fake_redis
 
    monkeypatch.setattr(redis_client, "get_client", fake_get_client)
    yield fake_redis