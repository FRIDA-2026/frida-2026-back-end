"""Tests for deletion certificate generation.

A deletion certificate is issued after the dataset row is already gone, which is
what separates it from the anonymization one: it can hold no foreign key back to
the dataset, and everything it attests has to be captured before the delete.
"""
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pypdf import PdfReader

from app.core.config import settings
from app.models.certificate import CertificateStatus, CertificateType
from app.repositories.certificate import CertificateRepository
from app.services.certificate import CertificateService
from tests.conftest import async_session_test

DELETED_AT = datetime(2026, 7, 20, 9, 15, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def certificates_dir(tmp_path, monkeypatch):
    """Issues certificates into the test's own tmp_path, so a failing test's PDF
    survives for inspection instead of being cleaned up."""
    monkeypatch.setattr(settings, "CERTIFICATES_DIR", tmp_path / "certificates")


@pytest.fixture
async def db_session():
    async with async_session_test() as session:
        yield session
        await session.rollback()


def _service(db_session) -> CertificateService:
    return CertificateService(CertificateRepository(db_session))


def _pdf_text(path: str) -> str:
    raw = "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
    return " ".join(raw.split())


async def test_deletion_certificate_records_what_was_deleted(db_session, test_user):
    """The dataset is already gone, so the record has to stand on its own: the
    name it had and the hash of the deletion event."""
    cert = await _service(db_session).generate_deletion_certificate(
        dataset_id=42,
        dataset_name="Censo Demografico 2026",
        owner_user_id=test_user.id,
        deletion_timestamp=DELETED_AT,
    )

    assert cert is not None
    assert cert.certificate_type == CertificateType.DELETION
    assert cert.dataset_name == "Censo Demografico 2026"
    assert cert.owner_user_id == test_user.id
    assert cert.status == CertificateStatus.COMPLETED


async def test_deletion_certificate_holds_no_foreign_key(db_session, test_user):
    """The dataset row is deleted before this runs, so a foreign key pointing at
    it would violate the constraint. Postgres rejects the insert outright."""
    cert = await _service(db_session).generate_deletion_certificate(
        dataset_id=42,
        dataset_name="Censo Demografico 2026",
        owner_user_id=test_user.id,
        deletion_timestamp=DELETED_AT,
    )

    assert cert.dataset_id is None


async def test_hash_comes_from_the_shared_deletion_utility(db_session, test_user):
    """The hash must be the Sprint 1.1 utility's output, not a reimplementation:
    anyone verifying the certificate recomputes it with that same function."""
    from app.services.hash import compute_deletion_hash

    cert = await _service(db_session).generate_deletion_certificate(
        dataset_id=42,
        dataset_name="Censo Demografico 2026",
        owner_user_id=test_user.id,
        deletion_timestamp=DELETED_AT,
    )

    expected = compute_deletion_hash(42, DELETED_AT, CertificateService.DELETION_STATUS)
    assert cert.hash_sha256 == expected
    # And it is a plain SHA-256 digest, matching what the column is sized for.
    assert len(cert.hash_sha256) == 64


async def test_pdf_states_what_the_deletion_certificate_attests(db_session, test_user):
    """The row carries no dataset_id, so the document is where the deleted
    dataset's id survives — without it the hash cannot be recomputed."""
    cert = await _service(db_session).generate_deletion_certificate(
        dataset_id=42,
        dataset_name="Censo Demografico 2026",
        owner_user_id=test_user.id,
        deletion_timestamp=DELETED_AT,
    )

    assert cert.pdf_path is not None
    assert Path(cert.pdf_path).exists()

    text = _pdf_text(cert.pdf_path)
    assert "Deletion Certificate" in text
    assert "FRIDA" in text
    assert "Censo Demografico 2026" in text
    assert "42" in text  # the deleted dataset's id, needed to verify the hash
    assert cert.hash_sha256 in text
    assert cert.certificate_identifier in text
    assert CertificateService.DELETION_STATUS in text
    assert "2026-07-20" in text and "09:15" in text
    # Canonical timestamp appears alongside the human-friendly one, so a
    # verifier can reconstruct the hash input.
    assert "2026-07-20T09:15:00+00:00" in text
    assert "sha256sum" in text


async def test_the_timestamp_is_when_the_row_died_not_when_the_pdf_was_written(
    monkeypatch, test_user
):
    """The document says "deletion timestamp", so it has to be the moment the
    dataset stopped existing. File cleanup runs between the commit and the
    certificate, and on a large file that is seconds, not microseconds."""
    import asyncio

    from sqlalchemy import select

    from app.models.certificate import Certificate
    from app.models.dataset import Dataset, DatasetStatus
    from app.repositories.background_task import BackgroundTaskRepository
    from app.repositories.dataset import DatasetRepository
    from app.services import dataset as dataset_service_module
    from app.services.dataset import DatasetService
    from app.tasks import certificate as certificate_tasks

    monkeypatch.setattr(certificate_tasks, "_dispatch_certificate_email", lambda cert: None)

    SLOW_CLEANUP = 0.3

    async def _slow_remove(self, path):
        await asyncio.sleep(SLOW_CLEANUP)

    monkeypatch.setattr(DatasetService, "_remove_file", _slow_remove)

    async with async_session_test() as session:
        dataset = Dataset(
            title="Censo Demografico 2026",
            abstract="Abstract long enough to pass validation.",
            description="Description",
            keywords=["censo", "demografico", "2026"],
            keywords_number=3,
            owners_number=0,
            uploaded_by_user_id=test_user.id,
            is_deleted=False,
            status=DatasetStatus.PROCESSED,
            file_path="/tmp/whatever.csv",  # _remove_file is stubbed out
        )
        session.add(dataset)
        await session.commit()
        await session.refresh(dataset)

        service = DatasetService(
            DatasetRepository(session), BackgroundTaskRepository(session)
        )
        await service.delete_dataset(
            user=test_user, dataset_id=dataset.id, password="password123"
        )
        finished_at = datetime.now(timezone.utc)

    async with async_session_test() as check:
        cert = (await check.execute(select(Certificate))).scalars().first()

    # SQLite drops tzinfo on the way back out; Postgres keeps it, since the column
    # is DateTime(timezone=True). Both are UTC either way.
    issued_at = cert.execution_timestamp
    if issued_at.tzinfo is None:
        issued_at = issued_at.replace(tzinfo=timezone.utc)

    # Captured before the cleanup, so it predates the end of the request by at
    # least however long the cleanup took.
    assert (finished_at - issued_at).total_seconds() >= SLOW_CLEANUP


async def test_a_naive_timestamp_is_rejected_rather_than_guessed(db_session, test_user):
    """Normalising a naive timestamp means picking a zone for it, and picking
    wrong hashes the wrong instant into a certificate that still looks valid.
    Rejecting keeps the mistake visible."""
    with pytest.raises(ValueError, match="timezone-aware"):
        await _service(db_session).generate_deletion_certificate(
            dataset_id=42,
            dataset_name="Censo Demografico 2026",
            owner_user_id=test_user.id,
            deletion_timestamp=datetime(2026, 7, 20, 9, 15),  # no tzinfo
        )


async def test_deleting_a_dataset_issues_its_certificate(monkeypatch, test_user, tmp_path):
    """The whole point of the feature: the certificate has to come out of the real
    deletion flow, not only from calling the service directly."""
    from sqlalchemy import select

    from app.models.certificate import Certificate
    from app.models.dataset import Dataset, DatasetStatus
    from app.repositories.background_task import BackgroundTaskRepository
    from app.repositories.dataset import DatasetRepository
    from app.services.dataset import DatasetService
    from app.tasks import certificate as certificate_tasks

    queued = []
    monkeypatch.setattr(
        certificate_tasks, "_dispatch_certificate_email", lambda cert: queued.append(cert)
    )

    anonymized = tmp_path / "anonymized.csv"
    anonymized.write_bytes(b"name,age\n***,30\n")

    async with async_session_test() as session:
        dataset = Dataset(
            title="Censo Demografico 2026",
            abstract="Abstract long enough to pass validation.",
            description="Description",
            keywords=["censo", "demografico", "2026"],
            keywords_number=3,
            owners_number=0,
            uploaded_by_user_id=test_user.id,
            is_deleted=False,
            status=DatasetStatus.PROCESSED,
            file_path=str(anonymized),
        )
        session.add(dataset)
        await session.commit()
        await session.refresh(dataset)
        dataset_id = dataset.id

        service = DatasetService(
            DatasetRepository(session), BackgroundTaskRepository(session)
        )
        await service.delete_dataset(
            user=test_user, dataset_id=dataset_id, password="password123"
        )

    async with async_session_test() as check:
        assert (await check.get(Dataset, dataset_id)) is None  # really deleted
        cert = (
            await check.execute(
                select(Certificate).where(
                    Certificate.certificate_type == CertificateType.DELETION
                )
            )
        ).scalars().first()

    assert cert is not None
    assert cert.dataset_name == "Censo Demografico 2026"
    assert cert.owner_user_id == test_user.id
    assert cert.status == CertificateStatus.COMPLETED
    # The files are cleaned up before the certificate is issued, so by the time it
    # attests the deletion there is nothing of the dataset left.
    assert not anonymized.exists()
    assert queued, "the owner's notification was never queued"


async def test_a_broken_certificate_does_not_fail_the_deletion_request(monkeypatch, test_user):
    """delete_dataset calls the certificate without a guard of its own, so the
    whole promise rests on issue_deletion_certificate swallowing its failures.
    With the dataset already committed as deleted, the user must get a success
    response even when the certificate blows up."""
    from sqlalchemy import select

    from app.models.certificate import Certificate
    from app.models.dataset import Dataset, DatasetStatus
    from app.repositories.background_task import BackgroundTaskRepository
    from app.repositories.dataset import DatasetRepository
    from app.services.dataset import DatasetService
    from app.tasks import certificate as certificate_tasks

    async def _explode(*args, **kwargs):
        raise RuntimeError("database on fire")

    monkeypatch.setattr(certificate_tasks, "_issue_deletion_certificate", _explode)

    async with async_session_test() as session:
        dataset = Dataset(
            title="Censo Demografico 2026",
            abstract="Abstract long enough to pass validation.",
            description="Description",
            keywords=["censo", "demografico", "2026"],
            keywords_number=3,
            owners_number=0,
            uploaded_by_user_id=test_user.id,
            is_deleted=False,
            status=DatasetStatus.METADATA_ONLY,
            file_path=None,
            image_url=None,
        )
        session.add(dataset)
        await session.commit()
        await session.refresh(dataset)
        dataset_id = dataset.id

        service = DatasetService(
            DatasetRepository(session), BackgroundTaskRepository(session)
        )
        result = await service.delete_dataset(
            user=test_user, dataset_id=dataset_id, password="password123"
        )

    assert "permanently deleted" in result.message

    async with async_session_test() as check:
        assert (await check.get(Dataset, dataset_id)) is None  # the deletion held
        assert (await check.execute(select(Certificate))).scalars().first() is None


async def test_a_dataset_with_only_metadata_still_gets_its_certificate(monkeypatch, test_user):
    """The anonymization certificate skips a dataset with no file, since a file
    hash is what it attests. Deletion attests an event instead, and metadata is
    still personal data — owner names and ORCIDs — so erasing it is worth a
    certificate even though nothing was ever anonymized."""
    from sqlalchemy import select

    from app.models.certificate import Certificate
    from app.models.dataset import Dataset, DatasetStatus
    from app.repositories.background_task import BackgroundTaskRepository
    from app.repositories.dataset import DatasetRepository
    from app.services.dataset import DatasetService
    from app.tasks import certificate as certificate_tasks

    monkeypatch.setattr(
        certificate_tasks, "_dispatch_certificate_email", lambda cert: None
    )

    async with async_session_test() as session:
        dataset = Dataset(
            title="So Metadados",
            abstract="Abstract long enough to pass validation.",
            description="Description",
            keywords=["censo", "demografico", "2026"],
            keywords_number=3,
            owners_number=0,
            uploaded_by_user_id=test_user.id,
            is_deleted=False,
            status=DatasetStatus.METADATA_ONLY,
            file_path=None,  # never anonymized
            image_url=None,
        )
        session.add(dataset)
        await session.commit()
        await session.refresh(dataset)
        dataset_id = dataset.id

        service = DatasetService(
            DatasetRepository(session), BackgroundTaskRepository(session)
        )
        await service.delete_dataset(
            user=test_user, dataset_id=dataset_id, password="password123"
        )

    async with async_session_test() as check:
        cert = (
            await check.execute(
                select(Certificate).where(
                    Certificate.certificate_type == CertificateType.DELETION
                )
            )
        ).scalars().first()

    assert cert is not None
    assert cert.dataset_name == "So Metadados"
    assert cert.status == CertificateStatus.COMPLETED
    assert len(cert.hash_sha256) == 64


async def test_certificate_survives_a_database_that_enforces_foreign_keys(test_user):
    """SQLite leaves foreign keys unenforced by default, which is what lets a
    dataset_id pointing at a deleted row look fine in tests and fail in Postgres.
    With enforcement on, the deletion certificate still has to insert."""
    from sqlalchemy import text

    async with async_session_test() as session:
        await session.execute(text("PRAGMA foreign_keys=ON"))

        cert = await CertificateService(
            CertificateRepository(session)
        ).generate_deletion_certificate(
            dataset_id=999999,  # a dataset that does not exist, as after a delete
            dataset_name="Censo Demografico 2026",
            owner_user_id=test_user.id,
            deletion_timestamp=DELETED_AT,
        )
        await session.commit()

        assert cert.id is not None
        assert cert.dataset_id is None


async def test_certificate_failure_never_reaches_the_deletion(monkeypatch, caplog):
    """The dataset row is already committed as deleted when this runs. A broken
    certificate must stay a broken certificate: the deletion the user asked for
    has happened and must remain done."""
    import logging

    from app.tasks import certificate as certificate_tasks

    async def _explode(*args, **kwargs):
        raise RuntimeError("database on fire")

    monkeypatch.setattr(certificate_tasks, "_issue_deletion_certificate", _explode)

    with caplog.at_level(logging.ERROR):
        # must not raise
        await certificate_tasks.issue_deletion_certificate(
            db=None,
            dataset_id=42,
            dataset_name="Censo Demografico 2026",
            owner_user_id=1,
            deletion_timestamp=DELETED_AT,
        )

    assert "42" in caplog.text
    assert "database on fire" in caplog.text


async def test_broker_failure_never_reaches_the_deletion(monkeypatch, caplog):
    """Queuing the email talks to RabbitMQ, which can be down. That is still a
    certificate problem, not a deletion problem: the row is already gone and the
    user must not see the request fail."""
    import logging

    from app.tasks import certificate as certificate_tasks

    async def _issued(*args, **kwargs):
        return object()

    def _broker_down(certificate):
        raise RuntimeError("broker unreachable")

    monkeypatch.setattr(certificate_tasks, "_issue_deletion_certificate", _issued)
    monkeypatch.setattr(certificate_tasks, "_dispatch_certificate_email", _broker_down)

    with caplog.at_level(logging.ERROR):
        # must not raise
        await certificate_tasks.issue_deletion_certificate(
            db=None,
            dataset_id=42,
            dataset_name="Censo Demografico 2026",
            owner_user_id=1,
            deletion_timestamp=DELETED_AT,
        )

    assert "broker unreachable" in caplog.text


async def test_deletion_notification_uses_the_deletion_wording(monkeypatch, tmp_path):
    """Both certificate types ride the same task and queue, so the task is what
    has to pick the message. Telling an owner their deleted dataset 'has finished
    anonymizing' would be worse than sending nothing."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.security import get_password_hash
    from app.models.base import BaseModel
    from app.models.certificate import Certificate
    from app.models.user import User, UserRole, UserStatus
    from app.services.email import EmailService
    from app.tasks import certificate as certificate_tasks

    pdf = tmp_path / "deletion_certificate_x.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'del.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        owner = User(
            email="dono@test.com", first_name="Ana", last_name="Silva",
            hashed_password=get_password_hash("pw"), security_question="q",
            hashed_security_answer=get_password_hash("a"),
            status=UserStatus.ACTIVE, role=UserRole.CLIENT,
        )
        db.add(owner)
        await db.commit()
        await db.refresh(owner)
        db.add(Certificate(
            id=1, certificate_type=CertificateType.DELETION,
            dataset_id=None, dataset_name="Censo Demografico 2026",
            hash_sha256="a" * 64, certificate_identifier="cert-del-1",
            pdf_path=str(pdf), owner_user_id=owner.id,
        ))
        await db.commit()
    await engine.dispose()

    sent = {}

    async def _capture_deletion(**kwargs):
        sent["kind"] = "deletion"
        sent.update(kwargs)
        return True

    async def _capture_anonymization(**kwargs):
        sent["kind"] = "anonymization"
        return True

    monkeypatch.setattr(EmailService, "_is_configured", staticmethod(lambda: True))
    monkeypatch.setattr(
        EmailService, "send_deletion_certificate_email", staticmethod(_capture_deletion)
    )
    monkeypatch.setattr(
        EmailService, "send_certificate_email", staticmethod(_capture_anonymization)
    )
    monkeypatch.setattr(
        certificate_tasks,
        "create_async_engine",
        lambda *a, **kw: create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'del.db'}"),
    )

    assert await certificate_tasks._deliver_certificate_email(1) is True
    assert sent["kind"] == "deletion"
    assert sent["dataset_name"] == "Censo Demografico 2026"
    assert sent["email_to"] == "dono@test.com"


async def test_pdf_failure_still_records_the_deletion(db_session, test_user, monkeypatch):
    """A failed render must not cost the record: the hash is the proof that the
    deletion happened, and the document can be reissued from it."""
    from app.services import certificate as certificate_service

    def _explode(**kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(certificate_service, "generate_deletion_certificate_pdf", _explode)

    cert = await _service(db_session).generate_deletion_certificate(
        dataset_id=42,
        dataset_name="Censo Demografico 2026",
        owner_user_id=test_user.id,
        deletion_timestamp=DELETED_AT,
    )

    assert cert is not None
    assert cert.status == CertificateStatus.FAILURE
    assert cert.pdf_path is None
    assert len(cert.hash_sha256) == 64
