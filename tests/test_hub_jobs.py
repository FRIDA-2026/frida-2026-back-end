import io
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest

from app.models.dataset import Dataset, DatasetStatus
from app.models.hub_job import HubBatch, HubBatchStatus, HubJob, HubJobStatus
from app.models.peer import Peer, PeerStatus
from app.repositories.background_task import BackgroundTaskRepository
from app.repositories.dataset import DatasetRepository
from app.repositories.hub_batch import HubBatchRepository
from app.repositories.hub_job import HubJobRepository
from app.services.dataset import DatasetService
from app.services.hub_job import HubJobService
from app.services.strategies.pseudonymization import PseudonymizationMasking
from tests.conftest import async_session_test


@pytest.fixture
async def active_peer(client, test_user, admin_user, admin_token_headers, normal_user_token_headers):
    resp = await client.post(
        "/api/v1/peers/admin",
        headers=admin_token_headers,
        json={"user_id": test_user.id, "name": "test-peer", "region": "EU", "tier": "standard"},
    )
    assert resp.status_code == 201
    peer_id = resp.json()["id"]

    resp = await client.post(f"/api/v1/peers/{peer_id}/activate", headers=normal_user_token_headers)
    assert resp.status_code == 200
    data = resp.json()
    return {"id": peer_id, "token": data["api_token"], "headers": {"Authorization": f"Bearer {data['api_token']}"}}


@pytest.fixture
async def hub_job_with_batches(test_user, db_dataset, tmp_path):
    async with async_session_test() as session:
        job = HubJob(
            dataset_id=db_dataset.id,
            owner_user_id=test_user.id,
            method="structure_aware",
            params={"p": 1, "q": 1},
            columns=["email"],
            constraints={"region": "EU", "tier": "standard"},
            status=HubJobStatus.PROCESSING,
            total_batches=2,
            completed_batches=0,
            lease_seconds=300,
            encryption_token="test-token",
            meta_data={"stage": "waiting_for_peers"},
        )
        session.add(job)
        await session.commit()
        await session.refresh(job)

        job_dir = tmp_path / "hub_jobs" / str(job.id)
        job_dir.mkdir(parents=True, exist_ok=True)
        for i, content in enumerate(
            ["email\na@example.com\nb@example.com", "email\nc@example.com\nd@example.com"],
            start=1,
        ):
            path = job_dir / f"batch_{i:06d}.csv"
            path.write_text(content)
            session.add(
                HubBatch(
                    job_id=job.id,
                    sequence_number=i,
                    status=HubBatchStatus.PENDING,
                    raw_file_path=str(path),
                )
            )
        await session.commit()
    return job


@pytest.fixture
async def hub_job_service():
    async with async_session_test() as session:
        yield HubJobService(
            HubJobRepository(session),
            HubBatchRepository(session),
            DatasetService(DatasetRepository(session), BackgroundTaskRepository(session)),
        )


@pytest.mark.asyncio
async def test_peer_lifecycle(client, active_peer):
    assert active_peer["token"]
    resp = await client.get("/api/v1/peers/batches/next", headers=active_peer["headers"])
    assert resp.status_code == 204


@pytest.mark.asyncio
async def test_peer_poll_and_submit_batch(client, active_peer, hub_job_with_batches):
    resp = await client.get("/api/v1/peers/batches/next", headers=active_peer["headers"])
    assert resp.status_code == 200
    data = resp.json()
    assert data["job_id"] == hub_job_with_batches.id
    assert data["config"]["method"] == "structure_aware"

    anon_csv = data["csv"].replace("@", "***@")
    resp = await client.post(
        f"/api/v1/peers/batches/{data['batch_id']}/result",
        headers=active_peer["headers"],
        json={"csv": anon_csv},
    )
    assert resp.status_code == 200


@pytest.mark.asyncio
async def test_peer_submit_unmodified_result_fails(client, active_peer, hub_job_with_batches):
    resp = await client.get("/api/v1/peers/batches/next", headers=active_peer["headers"])
    data = resp.json()

    resp = await client.post(
        f"/api/v1/peers/batches/{data['batch_id']}/result",
        headers=active_peer["headers"],
        json={"csv": data["csv"]},
    )
    assert resp.status_code == 400


@pytest.mark.asyncio
async def test_job_binding_and_acceptance(hub_job_service, hub_job_with_batches, test_user):
    async with async_session_test() as session:
        peer = Peer(user_id=test_user.id, name="binder", status=PeerStatus.ACTIVE, region="EU", tier="standard")
        session.add(peer)
        await session.commit()
        await session.refresh(peer)

    for _ in range(2):
        payload = await hub_job_service.get_next_batch_for_peer(peer)
        anon_csv = payload.csv.replace("@", "***@")
        await hub_job_service.submit_batch_result(payload.batch_id, anon_csv, peer)

    job = await hub_job_service.hub_job_repository.get_by_id(hub_job_with_batches.id)
    assert job.status == HubJobStatus.AWAITING_ACCEPTANCE

    dataset = await hub_job_service.dataset_service.repository.db.get(Dataset, job.dataset_id)
    assert dataset.status == DatasetStatus.AWAITING_ACCEPTANCE

    with patch("app.tasks.certificate.generate_certificate_task") as mock_cert:
        await hub_job_service.accept_job(job.id, test_user)
        assert job.status == HubJobStatus.COMPLETED
        mock_cert.delay.assert_called_once()


@pytest.mark.asyncio
async def test_owner_cancel_job(hub_job_service, hub_job_with_batches, test_user):
    await hub_job_service.cancel_job(hub_job_with_batches.id, test_user)

    job = await hub_job_service.hub_job_repository.get_by_id(hub_job_with_batches.id)
    assert job.status == HubJobStatus.CANCELLED

    batches = await hub_job_service.hub_batch_repository.get_batches_by_job(job.id)
    assert all(b.status == HubBatchStatus.FAILED for b in batches)

    dataset = await hub_job_service.dataset_service.repository.db.get(Dataset, job.dataset_id)
    assert dataset.status == DatasetStatus.METADATA_ONLY


@pytest.mark.asyncio
async def test_lease_expiry_reassignment(hub_job_service, hub_job_with_batches, test_user):
    async with async_session_test() as session:
        p1 = Peer(user_id=test_user.id, name="first", status=PeerStatus.ACTIVE, region="EU", tier="standard")
        p2 = Peer(user_id=test_user.id, name="second", status=PeerStatus.ACTIVE, region="EU", tier="standard")
        session.add_all([p1, p2])
        await session.commit()
        await session.refresh(p1)
        await session.refresh(p2)

        batch = (await hub_job_service.hub_batch_repository.get_batches_by_job(hub_job_with_batches.id))[0]
        batch.status = HubBatchStatus.ASSIGNED
        batch.assigned_peer_id = p1.id
        batch.assigned_at = datetime.now(UTC) - timedelta(seconds=1000)
        await session.commit()

    payload = await hub_job_service.get_next_batch_for_peer(p2)
    assert payload.batch_id == batch.id

    reassigned = await hub_job_service.hub_batch_repository.get_by_id(batch.id)
    assert reassigned.assigned_peer_id == p2.id


@pytest.mark.asyncio
async def test_create_hub_job(client, test_user, db_dataset, normal_user_token_headers):
    with (
        patch("app.services.hub_job.generate_and_store_key") as mock_key,
        patch("app.tasks.hub_job.hub_split_batches_task") as mock_task,
    ):
        mock_key.return_value = b"0" * 32
        file_content = b"email\na@example.com"
        files = {"file": ("test.csv", io.BytesIO(file_content), "text/csv")}
        data = {
            "dataset_id": str(db_dataset.id),
            "columns": "email",
            "algorithm": "structure_aware",
            "params": '{"p":1,"q":1}',
        }

        resp = await client.post(
            "/api/v1/hub/jobs/",
            headers=normal_user_token_headers,
            files=files,
            data=data,
        )

        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "PENDING"
        assert body["method"] == "structure_aware"
        mock_task.delay.assert_called_once()


def test_pseudonymization_strategy():
    strategy = PseudonymizationMasking(token_length=16)
    tokens = {strategy.apply("foo") for _ in range(20)}
    assert all(t != "foo" for t in tokens)
    assert all(len(t) == 16 for t in tokens)
    assert len(tokens) == 20  # per-record randomness
