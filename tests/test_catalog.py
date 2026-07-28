import pytest

from app.models.dataset import Dataset, DatasetStatus
from app.models.user import User, UserRole, UserStatus
from tests.conftest import async_session_test


@pytest.fixture
async def other_user(setup_db):
    async with async_session_test() as session:
        user = User(
            email="other@example.com",
            first_name="Other",
            middle_name="",
            last_name="User",
            hashed_password="hashed",
            security_question="q",
            hashed_security_answer="a",
            status=UserStatus.ACTIVE,
            role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)
        return user


@pytest.mark.asyncio
async def test_publish_dataset(client, test_user, db_dataset, normal_user_token_headers):
    async with async_session_test() as session:
        dataset = await session.get(Dataset, db_dataset.id)
        dataset.status = DatasetStatus.PROCESSED
        await session.commit()

    resp = await client.post(
        f"/api/v1/datasets/{db_dataset.id}/publish",
        headers=normal_user_token_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["is_published"] is True
    assert body["published_at"] is not None


@pytest.mark.asyncio
async def test_list_catalog(client, test_user, db_dataset, other_user, normal_user_token_headers):
    # Create a second dataset and publish it
    async with async_session_test() as session:
        published = Dataset(
            title="Published Dataset",
            abstract="A public dataset abstract with enough words.",
            description="Description",
            keywords=["public", "dataset", "test"],
            keywords_number=3,
            owners_number=0,
            uploaded_by_user_id=test_user.id,
            is_deleted=False,
            status=DatasetStatus.PROCESSED,
            is_published=True,
        )
        unpublished = await session.get(Dataset, db_dataset.id)
        unpublished.status = DatasetStatus.PROCESSED
        unpublished.is_published = False
        session.add(published)
        await session.commit()

    # Use other_user's token to prove catalog is open to any authenticated user
    from app.core.security import create_access_token

    other_headers = {
        "Authorization": f"Bearer {create_access_token(subject=str(other_user.id), role=other_user.role.value)}"
    }

    resp = await client.get("/api/v1/catalog/datasets", headers=other_headers)
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1
    assert body["items"][0]["title"] == "Published Dataset"


@pytest.mark.asyncio
async def test_publish_forbidden(client, test_user, db_dataset, other_user):
    async with async_session_test() as session:
        dataset = await session.get(Dataset, db_dataset.id)
        dataset.status = DatasetStatus.PROCESSED
        await session.commit()

    from app.core.security import create_access_token

    other_headers = {
        "Authorization": f"Bearer {create_access_token(subject=str(other_user.id), role=other_user.role.value)}"
    }

    resp = await client.post(
        f"/api/v1/datasets/{db_dataset.id}/publish",
        headers=other_headers,
    )
    assert resp.status_code in {401, 403}
