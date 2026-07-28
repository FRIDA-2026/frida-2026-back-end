import asyncio
import itertools
import time
from pathlib import Path

import pytest
from pypdf import PdfReader

from app.core.config import settings
from app.models.certificate import CertificateStatus
from app.models.dataset import Dataset, DatasetStatus
from app.repositories.certificate import CertificateRepository
from app.services.certificate import CertificateService
from tests.conftest import async_session_test

ANONYMIZED_CSV = b"name,age\n***,30\n***,41\n"


@pytest.fixture(autouse=True)
def certificates_dir(tmp_path, monkeypatch):
    """Issues certificates into the test's own tmp_path.

    Nothing to clean up afterwards, and pytest keeps the last few runs' tmp_path
    around, so a failing test's PDF is still on disk to look at.
    """
    target = tmp_path / "certificates"
    monkeypatch.setattr(settings, "CERTIFICATES_DIR", target)
    return target


@pytest.fixture
async def db_session():
    async with async_session_test() as session:
        yield session
        await session.rollback()


@pytest.fixture
async def anonymized_dataset(test_user, tmp_path):
    """A dataset whose anonymization finished: real file on disk, so the service
    hashes real bytes instead of a patched open()."""
    csv_path = tmp_path / "anonymized.csv"
    csv_path.write_bytes(ANONYMIZED_CSV)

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
            canonical_path=str(csv_path),
            anonymization_algorithm="k_anonymity",
        )
        session.add(dataset)
        await session.commit()
        await session.refresh(dataset)
        return dataset


def _pdf_text(path: str) -> str:
    raw = "\n".join(page.extract_text() or "" for page in PdfReader(path).pages)
    return " ".join(raw.split())


def _service(db_session) -> CertificateService:
    """Composes the service the way the worker and the API dependencies do."""
    return CertificateService(CertificateRepository(db_session))


async def test_certificate_carries_a_pdf_that_attests_its_own_record(db_session, anonymized_dataset):
    """The row and the document must agree: a certificate whose PDF quotes a
    different hash would attest nothing."""
    cert = await _service(db_session).generate_anonymization_certificate(anonymized_dataset.id)

    assert cert.pdf_path is not None
    assert Path(cert.pdf_path).exists()

    text = _pdf_text(cert.pdf_path)
    assert cert.hash_sha256 in text
    assert cert.certificate_identifier in text
    assert "Censo Demografico 2026" in text
    # The row keeps the canonical key; the PDF shows the human label.
    assert cert.algorithm == "k_anonymity"
    assert "k-Anonymity" in text


async def test_hashing_does_not_freeze_the_event_loop(db_session, anonymized_dataset, monkeypatch):
    """Hashing reads a whole file, which on a multi-GB dataset takes real time.
    Run on the event loop, it would freeze every other request an API process is
    serving while it works."""
    from app.services import certificate as certificate_service

    hash_duration = 0.3

    def _slow_hash(path, *args, **kwargs):
        time.sleep(hash_duration)  # blocking, the way hashing a large file is
        return "a" * 64

    monkeypatch.setattr(certificate_service, "compute_sha256", _slow_hash)

    ticks: list[float] = []
    stop = False

    async def ticker():
        while not stop:
            ticks.append(time.monotonic())
            await asyncio.sleep(0.01)

    running = asyncio.create_task(ticker())
    await _service(db_session).generate_anonymization_certificate(anonymized_dataset.id)
    stop = True
    await running

    # A loop held by the hash leaves a gap the length of the hash between ticks.
    longest_gap = max(b - a for a, b in itertools.pairwise(ticks))
    assert longest_gap < hash_duration / 2, f"event loop was frozen for {longest_gap:.2f}s while hashing"


async def test_issued_certificate_is_completed(db_session, anonymized_dataset):
    """The model defaults to PENDING; a certificate that got its hash and its
    document is done, and must say so."""
    cert = await _service(db_session).generate_anonymization_certificate(anonymized_dataset.id)

    assert cert.status == CertificateStatus.COMPLETED


async def test_pdf_failure_still_records_what_was_certified(db_session, anonymized_dataset, monkeypatch):
    """The hash is what the certificate exists to prove; a failed render must not
    take it down with it. The record survives, marked FAILURE, and the PDF can be
    reissued from it later."""
    from app.services import certificate as certificate_service

    def _explode(**kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr(certificate_service, "generate_certificate_pdf", _explode)

    cert = await _service(db_session).generate_anonymization_certificate(anonymized_dataset.id)

    assert cert is not None
    assert cert.status == CertificateStatus.FAILURE
    assert cert.pdf_path is None
    assert len(cert.hash_sha256) == 64  # the hash survived the render failure
