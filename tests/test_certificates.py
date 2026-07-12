"""Tests for Sprint 10: Certificate generation and management.

RED phase — all tests should fail because the model, service, and routes
do not exist yet. Implement in order:
1. Certificate model in app/models/certificate.py
2. Migration for certificates table
3. Certificate service in app/services/certificate.py
4. Certificate routes in app/api/v1/routes/certificates.py
5. Register router in app/api/v1/routes/router.py
6. Hook into dataset deletion (app/services/dataset.py)
7. Hook into anonymization task (app/tasks/dataset.py)
"""
import hashlib
import pytest
from sqlalchemy import select

from app.models.dataset import Dataset, DatasetStatus
from app.models.user import UserRole
from app.core.security import get_password_hash

from tests.conftest import async_session_test


# ── Local fixtures ────────────────────────────────────────────────────────────

@pytest.fixture
async def db_session():
    async with async_session_test() as session:
        yield session
        await session.rollback()


@pytest.fixture
async def dataset_factory(test_user):
    """Factory fixture that creates a dataset with sensible defaults."""
    async def _make(**kwargs):
        defaults = dict(
            title="Test Dataset",
            abstract="This is a test dataset for testing purposes.",
            description="A longer description for the test dataset.",
            keywords=["test", "dataset", "certificate"],
            keywords_number=3,
            owners_number=0,
            uploaded_by_user_id=test_user.id,
            is_deleted=False,
            status=DatasetStatus.METADATA_ONLY.value,
            file_path=None,
        )
        defaults.update(kwargs)
        async with async_session_test() as session:
            d = Dataset(**defaults)
            session.add(d)
            await session.commit()
            await session.refresh(d)
            return d
    return _make


# ── Certificate Model Tests ──────────────────────────────────────────────────

class TestCertificateModel:
    async def test_create_anonymization_cert(self, db_session, dataset_factory):
        """Anonymization certificate stores algorithm, hash, and dataset info."""
        from app.models.certificate import Certificate

        dataset = await dataset_factory(status=DatasetStatus.PROCESSED, file_path="/tmp/test.csv")
        cert = Certificate(
            cert_type="anonymization",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            algorithm="proportional_masking",
            hash="sha256:abc123",
            cert_id="uuid-1",
            owner_user_id=dataset.uploaded_by_user_id,
        )
        db_session.add(cert)
        await db_session.commit()
        await db_session.refresh(cert)

        assert cert.id is not None
        assert cert.cert_type == "anonymization"
        assert cert.dataset_id == dataset.id
        assert cert.hash == "sha256:abc123"
        assert cert.status == "completed"

    async def test_create_deletion_cert(self, db_session, dataset_factory):
        """Deletion certificate stores deletion metadata."""
        from app.models.certificate import Certificate

        dataset = await dataset_factory(status=DatasetStatus.PROCESSED)
        cert = Certificate(
            cert_type="deletion",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            hash="sha256:deletion_record_hash",
            cert_id="uuid-2",
            owner_user_id=dataset.uploaded_by_user_id,
            algorithm=None,
        )
        db_session.add(cert)
        await db_session.commit()
        await db_session.refresh(cert)
        assert cert.cert_type == "deletion"
        assert cert.dataset_id == dataset.id

    async def test_certificate_has_unique_cert_id(self, db_session, dataset_factory):
        """cert_id is unique across all certificates."""
        from app.models.certificate import Certificate

        ds1 = await dataset_factory(title="DS1")
        ds2 = await dataset_factory(title="DS2")
        c1 = Certificate(
            cert_type="anonymization",
            dataset_id=ds1.id, dataset_name=ds1.title,
            hash="h1", cert_id="same-uuid", status="completed",
            owner_user_id=ds1.uploaded_by_user_id,
        )
        db_session.add(c1)
        await db_session.commit()

        c2 = Certificate(
            cert_type="deletion",
            dataset_id=ds2.id, dataset_name=ds2.title,
            hash="h2", cert_id="same-uuid", status="completed",
            owner_user_id=ds2.uploaded_by_user_id,
        )
        db_session.add(c2)
        from sqlalchemy.exc import IntegrityError
        with pytest.raises(IntegrityError):
            await db_session.commit()
        await db_session.rollback()

    async def test_deletion_cert_survives_dataset_delete(self, db_session, dataset_factory):
        """Certificate row persists after dataset is deleted (no FK cascade)."""
        from app.models.certificate import Certificate
        from sqlalchemy import text

        await db_session.execute(text("PRAGMA foreign_keys=ON"))

        dataset = await dataset_factory(title="ToBeDeleted")
        cert = Certificate(
            cert_type="deletion",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            hash="sha256:del",
            cert_id="uuid-survive",
            owner_user_id=dataset.uploaded_by_user_id,
        )
        db_session.add(cert)
        await db_session.commit()

        await db_session.delete(dataset)
        await db_session.commit()

        result = await db_session.execute(
            select(Certificate).where(Certificate.cert_id == "uuid-survive")
        )
        saved_cert = result.scalar_one_or_none()
        assert saved_cert is not None
        assert saved_cert.dataset_name == "ToBeDeleted"


# ── Service / generation tests ───────────────────────────────────────────────

class TestGenerateAnonymizationCertificate:
    async def test_generate_after_anonymization(self, db_session, dataset_factory, monkeypatch):
        """Calling generate_anonymization_certificate creates a cert row with correct hash."""
        from app.services.certificate import generate_anonymization_certificate

        dataset = await dataset_factory(
            status=DatasetStatus.PROCESSED,
            file_path="/tmp/fake_anon.csv",
        )
        monkeypatch.setattr("builtins.open", lambda *a, **k: __import__("io").BytesIO(b"fake,data\n1,2\n"))
        monkeypatch.setattr("os.path.exists", lambda p: True)

        cert = await generate_anonymization_certificate(db_session, dataset.id)
        assert cert is not None
        assert cert.cert_type == "anonymization"
        assert cert.dataset_id == dataset.id
        expected_hash = hashlib.sha256(b"fake,data\n1,2\n").hexdigest()
        assert cert.hash == f"sha256:{expected_hash}"

    async def test_skip_if_no_file(self, db_session, dataset_factory):
        """Anonymization cert generation skips (no error) if dataset has no file_path."""
        from app.services.certificate import generate_anonymization_certificate

        dataset = await dataset_factory(status=DatasetStatus.METADATA_ONLY, file_path=None)
        cert = await generate_anonymization_certificate(db_session, dataset.id)
        assert cert is None


class TestGenerateDeletionCertificate:
    async def test_generate_after_deletion(self, db_session, dataset_factory):
        """Calling generate_deletion_certificate creates a cert row."""
        from app.services.certificate import generate_deletion_certificate

        dataset = await dataset_factory(title="DelMe")
        cert = await generate_deletion_certificate(
            db_session, dataset_id=dataset.id, dataset_name=dataset.title,
            owner_user_id=dataset.uploaded_by_user_id,
        )
        assert cert is not None
        assert cert.cert_type == "deletion"
        assert cert.dataset_id == dataset.id
        assert cert.dataset_name == "DelMe"


# ── API endpoint tests ───────────────────────────────────────────────────────

class TestCertificatesAPI:
    async def test_list_my_certificates(self, client, normal_user_token_headers, db_session, dataset_factory):
        """GET /certificates returns only the current user's certificates."""
        from app.models.certificate import Certificate

        dataset = await dataset_factory()
        c = Certificate(
            cert_type="anonymization", dataset_id=dataset.id, dataset_name=dataset.title,
            hash="sha256:xyz", cert_id="list-test-1",
            owner_user_id=dataset.uploaded_by_user_id,
        )
        db_session.add(c)

        # Add a certificate for a different user to verify server-side filtering
        from app.models.user import User
        other_user = User(
            email="other-list@test.com", first_name="Other", last_name="User",
            hashed_password=get_password_hash("pw"),
            security_question="What's your pet name?",
            hashed_security_answer=get_password_hash("Rex"),
            status="ACTIVE", role=UserRole.CLIENT,
        )
        db_session.add(other_user)
        await db_session.commit()
        await db_session.refresh(other_user)

        other_dataset = await dataset_factory(title="Other DS", uploaded_by_user_id=other_user.id)
        other_cert = Certificate(
            cert_type="anonymization", dataset_id=other_dataset.id, dataset_name=other_dataset.title,
            hash="sha256:other", cert_id="list-test-2",
            owner_user_id=other_user.id,
        )
        db_session.add(other_cert)
        await db_session.commit()

        response = await client.get("/api/v1/certificates/", headers=normal_user_token_headers)
        assert response.status_code == 200
        data = response.json()
        cert_ids = {item["cert_id"] for item in data["data"]}
        assert cert_ids == {"list-test-1"}

    async def test_list_certificates_empty(self, client, normal_user_token_headers):
        """GET /certificates returns empty list for user with no certs."""
        response = await client.get("/api/v1/certificates/", headers=normal_user_token_headers)
        assert response.status_code == 200
        assert response.json()["data"] == []

    async def test_list_certificates_requires_auth(self, client):
        """GET /certificates returns 401 without auth."""
        response = await client.get("/api/v1/certificates/")
        assert response.status_code == 401

    async def test_download_certificate(self, client, normal_user_token_headers, db_session, dataset_factory):
        """GET /certificates/{id}/download returns certificate metadata as JSON."""
        from app.models.certificate import Certificate

        dataset = await dataset_factory()
        c = Certificate(
            cert_type="anonymization", dataset_id=dataset.id, dataset_name=dataset.title,
            hash="sha256:abc1223", cert_id="dl-test-1",
            owner_user_id=dataset.uploaded_by_user_id,
        )
        db_session.add(c)
        await db_session.commit()

        response = await client.get(f"/api/v1/certificates/{c.id}/download", headers=normal_user_token_headers)
        assert response.status_code == 200
        body = response.json()
        assert body["cert_id"] == "dl-test-1"
        assert body["cert_type"] == "anonymization"

    async def test_download_other_users_cert_returns_404(self, client, normal_user_token_headers, db_session, dataset_factory):
        """Cannot download another user's certificate."""
        from app.models.certificate import Certificate
        from app.models.user import User

        other_user = User(
            email="other@test.com", first_name="Other", last_name="User",
            hashed_password=get_password_hash("pw"),
            security_question="What's your pet name?",
            hashed_security_answer=get_password_hash("Rex"),
            status="ACTIVE", role=UserRole.CLIENT,
        )
        db_session.add(other_user)
        await db_session.commit()
        await db_session.refresh(other_user)

        dataset = await dataset_factory()
        c = Certificate(
            cert_type="anonymization", dataset_id=dataset.id, dataset_name=dataset.title,
            hash="sha256:zzz", cert_id="dl-test-2",
            owner_user_id=other_user.id,
        )
        db_session.add(c)
        await db_session.commit()

        response = await client.get(f"/api/v1/certificates/{c.id}/download", headers=normal_user_token_headers)
        assert response.status_code == 404
