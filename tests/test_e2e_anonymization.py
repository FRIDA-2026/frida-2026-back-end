import contextlib
import glob
import io
import os
import shutil
from pathlib import Path

import polars as pl
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import create_engine
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.celery_app import celery_app
from app.core.config import settings
from app.core.database import get_db
from app.core.security import create_access_token, get_password_hash
from app.main import app
from app.models.base import BaseModel
from app.models.dataset import Dataset, DatasetStatus
from app.models.user import User, UserRole, UserStatus


@pytest.fixture(autouse=True)
def cleanup_generated_files():
    before = set(glob.glob(str(settings.TEMP_DIR / "*")))
    yield
    after = set(glob.glob(str(settings.TEMP_DIR / "*")))
    for f in after - before:
        with contextlib.suppress(OSError):
            if os.path.isfile(f):
                os.remove(f)
            elif os.path.isdir(f):
                shutil.rmtree(f)


@pytest.fixture
async def e2e_client(tmp_path, monkeypatch):
    """
    Provide an API client whose async DB and the Celery worker's sync DB share
    a temporary SQLite file. This is what lets an end-to-end test upload a file,
    run the Celery chain in eager mode, and inspect the resulting dataset row.
    """
    db_path = tmp_path / "e2e.db"
    async_url = f"sqlite+aiosqlite:///{db_path}"
    sync_url = f"sqlite:///{db_path}"

    async_engine = create_async_engine(
        async_url,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    sync_engine = create_engine(
        sync_url,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    async_session_factory = async_sessionmaker(async_engine, expire_on_commit=False)
    sync_session_factory = sessionmaker(sync_engine, autocommit=False, autoflush=False)

    async with async_engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)

    async def override_get_db():
        async with async_session_factory() as session:
            yield session

    original_override = app.dependency_overrides.get(get_db)
    app.dependency_overrides[get_db] = override_get_db
    monkeypatch.setattr("app.tasks.dataset.SyncSessionLocal", sync_session_factory)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client, async_session_factory

    if original_override is not None:
        app.dependency_overrides[get_db] = original_override
    else:
        app.dependency_overrides.pop(get_db, None)


@pytest.fixture
def celery_eager_mode():
    """Run Celery tasks synchronously inside the test process with a memory backend."""
    original = {
        "task_always_eager": celery_app.conf.task_always_eager,
        "task_eager_propagates": celery_app.conf.task_eager_propagates,
        "result_backend": celery_app.conf.result_backend,
    }
    celery_app.conf.update(
        task_always_eager=True,
        task_eager_propagates=True,
        result_backend="cache+memory://",
    )
    celery_app._backend_cache = None
    celery_app._local.backend = None
    yield
    celery_app.conf.update(original)
    celery_app._backend_cache = None
    celery_app._local.backend = None


@pytest.fixture
def encryption_keys(monkeypatch):
    """Replace Redis-backed key storage with a simple in-memory dict for tests."""
    keys = {}

    async def fake_generate_and_store_key(token):
        key = os.urandom(32)
        keys[token] = key
        return key

    def fake_get_key_sync(token):
        if token not in keys:
            raise RuntimeError(f"Encryption key for token {token} not found.")
        return keys[token]

    async def fake_destroy_key(token):
        keys.pop(token, None)

    def fake_destroy_key_sync(token):
        keys.pop(token, None)

    monkeypatch.setattr("app.services.anonymization.generate_and_store_key", fake_generate_and_store_key)
    monkeypatch.setattr("app.tasks.dataset.get_key_sync", fake_get_key_sync)
    monkeypatch.setattr("app.services.anonymization.destroy_key", fake_destroy_key)
    monkeypatch.setattr("app.tasks.dataset.destroy_key_sync", fake_destroy_key_sync)


async def _create_user_and_dataset(async_session_factory):
    async with async_session_factory() as session:
        user = User(
            email="e2e@example.com",
            first_name="E2E",
            middle_name="User",
            last_name="Test",
            hashed_password=get_password_hash("password123"),
            security_question="Pet?",
            hashed_security_answer=get_password_hash("Rex"),
            status=UserStatus.ACTIVE,
            role=UserRole.CLIENT,
        )
        session.add(user)
        await session.commit()
        await session.refresh(user)

        dataset = Dataset(
            title="E2E Dataset",
            abstract="This is a test abstract with enough words.",
            description="Description",
            keywords=["test", "e2e", "proportional"],
            keywords_number=3,
            owners_number=0,
            uploaded_by_user_id=user.id,
            is_deleted=False,
        )
        session.add(dataset)
        await session.commit()
        await session.refresh(dataset)
        return user, dataset


@pytest.mark.asyncio
async def test_e2e_anonymize_csv_proportional(e2e_client, celery_eager_mode, encryption_keys, monkeypatch):
    """
    Full upload -> encrypt -> dispatch Celery chain -> anonymize -> persist flow.

    Verifies the resulting dataset row is PROCESSED, points to a real CSV, and
    that the selected column has been masked while the unselected column is
    untouched.
    """
    client, async_session_factory = e2e_client

    # Skip certificate generation in this test; it is covered separately and adds
    # mailer/Redis/template complexity that is not the focus here.
    monkeypatch.setattr("app.tasks.dataset.generate_certificate_for_dataset", lambda dataset_id: None)

    user, dataset = await _create_user_and_dataset(async_session_factory)
    token = create_access_token(subject=str(user.id), role=user.role.value)
    headers = {"Authorization": f"Bearer {token}"}

    csv_content = b"email,name\ntest@example.com,Alice\ntest2@example.com,Bob"
    files = {"file": ("e2e.csv", csv_content, "text/csv")}
    data = {"columns": "email", "alpha": "0.5"}

    response = await client.post(
        f"/api/v1/anonymization/{dataset.id}/proportional",
        headers=headers,
        files=files,
        data=data,
    )
    assert response.status_code == 200
    body = response.json()
    assert "task_id" in body

    task_response = await client.get(f"/api/v1/tasks/{body['task_id']}", headers=headers)
    assert task_response.status_code == 200
    timing = task_response.json()["meta_data"]["timing"]
    assert timing["job_id"] == body["task_id"]
    assert timing["dataset_id"] == dataset.id
    assert timing["algorithm"] == "proportional"
    assert timing["params"] == {"alpha": 0.5}
    assert timing["outcome"] == "success"
    for name in (
        "upload_reception",
        "queue_wait",
        "validation_parsing",
        "anonymization",
        "output_artifact_generation",
        "result_persistence",
        "availability_for_download",
    ):
        phase = timing["phases"][name]
        assert phase["start"] <= phase["end"]
        assert phase["duration_ms"] >= 0
    phase_total = sum(p["duration_ms"] for p in timing["phases"].values())
    assert abs(timing["duration_ms"] - phase_total - timing["overhead_ms"]) < 0.01

    # The chain ran synchronously in eager mode; the DB should already be PROCESSED.
    async with async_session_factory() as session:
        updated = await session.get(Dataset, dataset.id)
        assert updated.status == DatasetStatus.PROCESSED
        assert updated.anonymization_algorithm == "proportional"
        assert updated.canonical_path is not None
        output_path = updated.canonical_path

    assert Path(output_path).exists()

    df = pl.read_parquet(output_path)
    assert "email" in df.columns
    assert "name" in df.columns

    # The selected column must be masked, the unselected column must be preserved.
    original_emails = {"test@example.com", "test2@example.com"}
    anonymized_emails = set(df["email"].to_list())
    assert not anonymized_emails & original_emails

    names = df["name"].to_list()
    assert names == ["Alice", "Bob"]

    # The file lives under the processed datasets directory.
    assert str(output_path).startswith(str(settings.PROCESSED_DIR))

    download = await client.get(f"/api/v1/datasets/{dataset.id}/download?format=parquet", headers=headers)
    assert download.status_code == 200
    download_task = (await client.get(f"/api/v1/tasks/{download.headers['x-download-job-id']}", headers=headers)).json()
    assert download_task["timing"]["source_job_id"] == body["task_id"]
    assert download_task["timing"]["algorithm"] == "proportional"


@pytest.mark.asyncio
async def test_e2e_upload_parquet_produces_correct_canonical_content(e2e_client, celery_eager_mode, encryption_keys):
    """
    Regression test: uploading a real .parquet file through the two-phase
    pipeline's /upload endpoint must produce a canonical file containing the
    actual uploaded data, not corrupted or empty content.

    Before the FormatReaderAdapter fix, the full read inside
    _decrypt_and_write_raw_parquet was hardcoded to Format.CSV regardless of
    the format FormatReader.detect() actually found. A real Parquet upload
    was silently misread as garbled CSV text: the task still reported
    SUCCESS with a plausible-looking column list (taken from an earlier,
    separate sniff-buffer read that *did* use the correct reader), while the
    canonical Parquet file itself ended up with 0 rows and nonsense columns.
    """
    client, async_session_factory = e2e_client
    user, dataset = await _create_user_and_dataset(async_session_factory)
    token = create_access_token(subject=str(user.id), role=user.role.value)
    headers = {"Authorization": f"Bearer {token}"}

    original_df = pl.DataFrame({"email": ["a@example.com", "b@example.com"], "name": ["Alice", "Bob"]})
    buf = io.BytesIO()
    original_df.write_parquet(buf)
    files = {"file": ("upload.parquet", buf.getvalue(), "application/octet-stream")}

    response = await client.post(f"/api/v1/anonymization/{dataset.id}/upload", headers=headers, files=files)
    assert response.status_code == 200

    async with async_session_factory() as session:
        updated = await session.get(Dataset, dataset.id)
        assert updated.status == DatasetStatus.UPLOADED
        assert updated.original_format == "parquet"
        canonical_path = updated.canonical_path

    assert Path(canonical_path).exists()
    result = pl.read_parquet(canonical_path)
    assert result.to_dicts() == original_df.to_dicts()


@pytest.mark.asyncio
async def test_e2e_upload_csv_records_original_format(e2e_client, celery_eager_mode, encryption_keys):
    """Backward-compat check: a plain .csv upload through the two-phase
    pipeline must still record original_format == 'csv', same as before
    original_format wiring existed (it's the column's DB default, but this
    proves the pipeline sets it explicitly rather than relying on that)."""
    client, async_session_factory = e2e_client
    user, dataset = await _create_user_and_dataset(async_session_factory)
    token = create_access_token(subject=str(user.id), role=user.role.value)
    headers = {"Authorization": f"Bearer {token}"}

    csv_content = b"email,name\ntest@example.com,Alice\ntest2@example.com,Bob"
    files = {"file": ("upload.csv", csv_content, "text/csv")}

    response = await client.post(f"/api/v1/anonymization/{dataset.id}/upload", headers=headers, files=files)
    assert response.status_code == 200

    async with async_session_factory() as session:
        updated = await session.get(Dataset, dataset.id)
        assert updated.status == DatasetStatus.UPLOADED
        assert updated.original_format == "csv"


@pytest.mark.asyncio
async def test_two_step_timings_link_jobs_without_including_user_wait(
    e2e_client, celery_eager_mode, encryption_keys, monkeypatch
):
    client, async_session_factory = e2e_client
    monkeypatch.setattr("app.tasks.dataset.generate_certificate_for_dataset", lambda dataset_id: None)
    user, dataset = await _create_user_and_dataset(async_session_factory)
    headers = {"Authorization": f"Bearer {create_access_token(subject=str(user.id), role=user.role.value)}"}

    upload = await client.post(
        f"/api/v1/anonymization/{dataset.id}/upload",
        headers=headers,
        files={"file": ("upload.csv", b"email,name\na@example.com,Alice", "text/csv")},
    )
    assert upload.status_code == 200
    upload_id = upload.json()["task_id"]

    anonymize = await client.post(
        f"/api/v1/anonymization/{dataset.id}/proportional",
        headers=headers,
        data={"columns": "email", "alpha": "0.5"},
    )
    assert anonymize.status_code == 200
    anonymize_id = anonymize.json()["task_id"]
    assert anonymize_id != upload_id

    upload_task = (await client.get(f"/api/v1/tasks/{upload_id}", headers=headers)).json()
    anonymize_task = (await client.get(f"/api/v1/tasks/{anonymize_id}", headers=headers)).json()
    assert upload_task["timing"]["outcome"] == "success"
    assert anonymize_task["timing"]["outcome"] == "success"
    assert anonymize_task["timing"]["source_upload_job_id"] == upload_id
    assert "queue_wait" in upload_task["timing"]["phases"]
    assert "queue_wait" in anonymize_task["timing"]["phases"]
    assert "upload_reception" not in anonymize_task["timing"]["phases"]


@pytest.mark.asyncio
async def test_e2e_chained_anonymize_records_original_format(
    e2e_client, celery_eager_mode, encryption_keys, monkeypatch
):
    """The one-shot (chained) flow -- upload + anonymize in a single request,
    via a strategy-specific endpoint -- has no separate UPLOADED checkpoint,
    but must still record original_format once the dataset reaches PROCESSED."""
    client, async_session_factory = e2e_client
    monkeypatch.setattr("app.tasks.dataset.generate_certificate_for_dataset", lambda dataset_id: None)

    user, dataset = await _create_user_and_dataset(async_session_factory)
    token = create_access_token(subject=str(user.id), role=user.role.value)
    headers = {"Authorization": f"Bearer {token}"}

    original_df = pl.DataFrame({"email": ["test@example.com", "test2@example.com"], "name": ["Alice", "Bob"]})
    buf = io.BytesIO()
    original_df.write_parquet(buf)
    files = {"file": ("e2e.parquet", buf.getvalue(), "application/octet-stream")}
    data = {"columns": "email", "alpha": "0.5"}

    response = await client.post(
        f"/api/v1/anonymization/{dataset.id}/proportional", headers=headers, files=files, data=data
    )
    assert response.status_code == 200

    async with async_session_factory() as session:
        updated = await session.get(Dataset, dataset.id)
        assert updated.status == DatasetStatus.PROCESSED
        assert updated.original_format == "parquet"
