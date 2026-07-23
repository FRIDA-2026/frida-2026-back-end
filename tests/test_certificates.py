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
import socket
import os
import subprocess
import asyncpg

from sqlalchemy import select
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker

from app.core.security import get_password_hash
from app.core.config import settings
from app.models.dataset import Dataset, DatasetStatus
from app.models.user import User, UserRole, UserStatus
from app.models.certificate import Certificate, CertificateType, CertificateStatus
from app.services.hash import compute_deletion_hash

from tests.conftest import async_session_test
from datetime import datetime, timezone, timedelta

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
            certificate_type="ANONYMIZATION",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            algorithm="proportional_masking",
            hash_sha256="abc123",
            certificate_identifier="uuid-1",
            owner_user_id=dataset.uploaded_by_user_id,
        )
        db_session.add(cert)
        await db_session.commit()
        await db_session.refresh(cert)

        assert cert.id is not None
        assert cert.certificate_type == "ANONYMIZATION"
        assert cert.dataset_id == dataset.id
        assert cert.hash_sha256 == "abc123"
        assert cert.status == "PENDING"

    async def test_create_deletion_cert(self, db_session, dataset_factory):
        """Deletion certificate stores deletion metadata."""
        from app.models.certificate import Certificate

        dataset = await dataset_factory(status=DatasetStatus.PROCESSED)
        cert = Certificate(
            certificate_type="DELETION",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            hash_sha256="deletion_record_hash",
            certificate_identifier="uuid-2",
            owner_user_id=dataset.uploaded_by_user_id,
            algorithm=None,
        )
        db_session.add(cert)
        await db_session.commit()
        await db_session.refresh(cert)
        assert cert.certificate_type == "DELETION"
        assert cert.dataset_id == dataset.id

    async def test_certificate_has_unique_cert_id(self, db_session, dataset_factory):
        """certificate_identifier is unique across all certificates."""
        from app.models.certificate import Certificate

        ds1 = await dataset_factory(title="DS1")
        ds2 = await dataset_factory(title="DS2")
        c1 = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=ds1.id,
            dataset_name=ds1.title,
            hash_sha256="h1",
            certificate_identifier="same-uuid",
            status="COMPLETED",
            owner_user_id=ds1.uploaded_by_user_id,
        )
        db_session.add(c1)
        await db_session.commit()

        c2 = Certificate(
            certificate_type="DELETION",
            dataset_id=ds2.id,
            dataset_name=ds2.title,
            hash_sha256="h2",
            certificate_identifier="same-uuid",
            status="COMPLETED",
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
            certificate_type="DELETION",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            hash_sha256="del",
            certificate_identifier="uuid-survive",
            owner_user_id=dataset.uploaded_by_user_id,
        )
        db_session.add(cert)
        await db_session.commit()

        await db_session.delete(dataset)
        await db_session.commit()

        result = await db_session.execute(
            select(Certificate).where(Certificate.certificate_identifier == "uuid-survive")
        )
        saved_cert = result.scalar_one_or_none()
        assert saved_cert is not None
        assert saved_cert.dataset_name == "ToBeDeleted"


# ── Service / generation tests ───────────────────────────────────────────────


class TestGenerateAnonymizationCertificate:
    async def test_generate_after_anonymization(self, db_session, dataset_factory, monkeypatch):
        """Calling generate_anonymization_certificate creates a cert row with correct hash."""
        from app.repositories.certificate import CertificateRepository
        from app.services.certificate import CertificateService

        dataset = await dataset_factory(
            status=DatasetStatus.PROCESSED,
            file_path="/tmp/fake_anon.csv",
        )
        monkeypatch.setattr(
            "builtins.open",
            lambda *a, **k: __import__("io").BytesIO(b"fake,data\n1,2\n"),
        )
        monkeypatch.setattr("os.path.exists", lambda p: True)

        service = CertificateService(CertificateRepository(db_session))
        cert = await service.generate_anonymization_certificate(dataset.id)
        assert cert is not None
        assert cert.certificate_type == "ANONYMIZATION"
        assert cert.dataset_id == dataset.id
        expected_hash = hashlib.sha256(b"fake,data\n1,2\n").hexdigest()
        assert cert.hash_sha256 == expected_hash

    async def test_skip_if_no_file(self, db_session, dataset_factory):
        """Anonymization cert generation skips (no error) if dataset has no file_path."""
        from app.repositories.certificate import CertificateRepository
        from app.services.certificate import CertificateService

        dataset = await dataset_factory(status=DatasetStatus.METADATA_ONLY, file_path=None)
        service = CertificateService(CertificateRepository(db_session))
        cert = await service.generate_anonymization_certificate(dataset.id)
        assert cert is None


class TestGenerateDeletionCertificate:
    async def test_generate_after_deletion(self, db_session, dataset_factory):
        """Calling generate_deletion_certificate creates a cert row."""
        from app.repositories.certificate import CertificateRepository
        from app.services.certificate import CertificateService

        dataset = await dataset_factory(title="DelMe")
        service = CertificateService(CertificateRepository(db_session))
        cert = await service.generate_deletion_certificate(
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            owner_user_id=dataset.uploaded_by_user_id,
        )
        assert cert is not None
        assert cert.certificate_type == "DELETION"
        # No foreign key: this runs after the dataset row is gone, so pointing at
        # it violates the constraint. The id lives on the PDF instead.
        assert cert.dataset_id is None
        assert cert.dataset_name == "DelMe"


# ── API endpoint tests ───────────────────────────────────────────────────────


class TestCertificatesAPI:
    async def test_list_my_certificates(self, client, normal_user_token_headers, db_session, dataset_factory):
        """GET /certificates returns only the current user's certificates."""
        from app.models.certificate import Certificate

        dataset = await dataset_factory()
        c = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            hash_sha256="xyz",
            certificate_identifier="list-test-1",
            owner_user_id=dataset.uploaded_by_user_id,
        )
        db_session.add(c)

        # Add a certificate for a different user to verify server-side filtering
        from app.models.user import User

        other_user = User(
            email="other-list@test.com",
            first_name="Other",
            last_name="User",
            hashed_password=get_password_hash("pw"),
            security_question="What's your pet name?",
            hashed_security_answer=get_password_hash("Rex"),
            status="ACTIVE",
            role=UserRole.CLIENT,
        )
        db_session.add(other_user)
        await db_session.commit()
        await db_session.refresh(other_user)

        other_dataset = await dataset_factory(title="Other DS", uploaded_by_user_id=other_user.id)
        other_cert = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=other_dataset.id,
            dataset_name=other_dataset.title,
            hash_sha256="other",
            certificate_identifier="list-test-2",
            owner_user_id=other_user.id,
        )
        db_session.add(other_cert)
        await db_session.commit()

        response = await client.get("/api/v1/certificates/", headers=normal_user_token_headers)
        assert response.status_code == 200
        data = response.json()
        cert_ids = {item["certificate_identifier"] for item in data["items"]}
        assert cert_ids == {"list-test-1"}

    async def test_list_certificates_empty(self, client, normal_user_token_headers):
        """GET /certificates returns empty list for user with no certs."""
        response = await client.get("/api/v1/certificates/", headers=normal_user_token_headers)
        assert response.status_code == 200
        assert response.json()["items"] == []

    async def test_list_certificates_requires_auth(self, client):
        """GET /certificates returns 401 without auth."""
        response = await client.get("/api/v1/certificates/")
        assert response.status_code == 401

    async def test_filter_certificates_by_type(self, client, normal_user_token_headers, db_session, dataset_factory):
        """GET /certificates/ returns certificates filtered by certificate_type."""
        from app.models.certificate import Certificate

        dataset = await dataset_factory()

        c1 = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            hash_sha256="hash1",
            certificate_identifier="type-test-1",
            owner_user_id=dataset.uploaded_by_user_id,
        )
        c2 = Certificate(
            certificate_type="DELETION",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            hash_sha256="hash2",
            certificate_identifier="type-test-2",
            owner_user_id=dataset.uploaded_by_user_id,
        )
        db_session.add_all([c1, c2])
        await db_session.commit()

        response = await client.get(
            "/api/v1/certificates/?certificate_type=DELETION",
            headers=normal_user_token_headers,
        )

        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["certificate_identifier"] == "type-test-2"

    async def test_filter_certificates_by_dataset_name(
        self, client, normal_user_token_headers, db_session, dataset_factory
    ):
        """GET /certificates/ returns certificates filtered by dataset_name (case-insensitive partial match)."""
        from app.models.certificate import Certificate

        ds1 = await dataset_factory(title="Censo Demografico 2026")
        ds2 = await dataset_factory(title="Dados Financeiros da Empresa")

        c1 = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=ds1.id,
            dataset_name=ds1.title,
            hash_sha256="h1",
            certificate_identifier="name-test-1",
            owner_user_id=ds1.uploaded_by_user_id,
        )
        c2 = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=ds2.id,
            dataset_name=ds2.title,
            hash_sha256="h2",
            certificate_identifier="name-test-2",
            owner_user_id=ds2.uploaded_by_user_id,
        )
        db_session.add_all([c1, c2])
        await db_session.commit()

        response = await client.get(
            "/api/v1/certificates/",
            params={"dataset_name__ilike": "censo"},
            headers=normal_user_token_headers,
        )

        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["certificate_identifier"] == "name-test-1"

    async def test_filter_certificates_by_algorithm(
        self, client, normal_user_token_headers, db_session, dataset_factory
    ):
        """GET /certificates/ returns certificates filtered by anonymization algorithm."""
        from app.models.certificate import Certificate

        dataset = await dataset_factory()

        c1 = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            algorithm="k_anonymity",
            hash_sha256="ha1",
            certificate_identifier="algo-test-1",
            owner_user_id=dataset.uploaded_by_user_id,
        )
        c2 = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            algorithm="differential_privacy",
            hash_sha256="ha2",
            certificate_identifier="algo-test-2",
            owner_user_id=dataset.uploaded_by_user_id,
        )
        db_session.add_all([c1, c2])
        await db_session.commit()

        response = await client.get(
            "/api/v1/certificates/?algorithm=differential_privacy",
            headers=normal_user_token_headers,
        )

        assert response.status_code == 200
        data = response.json()
        assert len(data["items"]) == 1
        assert data["items"][0]["certificate_identifier"] == "algo-test-2"

    async def test_download_certificate(self, client, normal_user_token_headers, db_session, dataset_factory):
        """GET /certificates/{id}/download returns certificate PDF file."""
        from app.models.certificate import Certificate
        import os

        dataset = await dataset_factory()

        # Create a fake PDF file for our validation to pass os.path.exists()
        fake_pdf_path = "/tmp/dl-test-1.pdf"
        with open(fake_pdf_path, "wb") as f:
            f.write(b"%PDF-1.4 Dummy")

        c = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            hash_sha256="abc1223",
            certificate_identifier="dl-test-1",
            owner_user_id=dataset.uploaded_by_user_id,
            pdf_path=fake_pdf_path,  # <-- Add the pdf_path to the certificate so the download endpoint can find it
        )
        db_session.add(c)
        await db_session.commit()

        response = await client.get(f"/api/v1/certificates/{c.id}/download", headers=normal_user_token_headers)
        assert response.status_code == 200
        assert response.headers["content-type"] == "application/pdf"
        assert response.content.startswith(b"%PDF")

    async def test_download_other_users_cert_returns_403(
        self, client, normal_user_token_headers, db_session, dataset_factory
    ):
        """Cannot download another user's certificate (Returns 403 Forbidden)."""
        from app.models.certificate import Certificate
        from app.models.user import User
        from app.core.security import get_password_hash
        from app.models.user import UserRole

        other_user = User(
            email="other@test.com",
            first_name="Other",
            last_name="User",
            hashed_password=get_password_hash("pw"),
            security_question="What's your pet name?",
            hashed_security_answer=get_password_hash("Rex"),
            status="ACTIVE",
            role=UserRole.CLIENT,
        )
        db_session.add(other_user)
        await db_session.commit()
        await db_session.refresh(other_user)

        dataset = await dataset_factory()
        c = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            hash_sha256="zzz",
            certificate_identifier="dl-test-2",
            owner_user_id=other_user.id,
            pdf_path="/tmp/fake.pdf",
        )
        db_session.add(c)
        await db_session.commit()

        response = await client.get(f"/api/v1/certificates/{c.id}/download", headers=normal_user_token_headers)

        # The assert changed from 404 to 403 to match our security rule
        assert response.status_code == 403

    async def test_get_certificate_success(self, client, normal_user_token_headers, db_session, dataset_factory):
        """GET /certificates/{id} returns 200 and the certificate data."""
        from app.models.certificate import Certificate

        dataset = await dataset_factory()
        c = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            hash_sha256="hash-success",
            certificate_identifier="get-test-1",
            owner_user_id=dataset.uploaded_by_user_id,
        )
        db_session.add(c)
        await db_session.commit()

        response = await client.get(f"/api/v1/certificates/{c.id}", headers=normal_user_token_headers)
        assert response.status_code == 200
        data = response.json()
        assert data["id"] == c.id
        assert data["certificate_identifier"] == "get-test-1"

    async def test_get_certificate_not_found(self, client, normal_user_token_headers):
        """GET /certificates/{id} returns 404 for non-existent ID."""
        response = await client.get("/api/v1/certificates/99999", headers=normal_user_token_headers)
        assert response.status_code == 404

    async def test_get_certificate_forbidden(self, client, normal_user_token_headers, db_session, dataset_factory):
        """GET /certificates/{id} returns 403 for another user's certificate."""
        from app.models.certificate import Certificate
        from app.models.user import User, UserRole
        from app.core.security import get_password_hash

        other_user = User(
            email="other_get@test.com",
            first_name="Other",
            last_name="User",
            hashed_password=get_password_hash("pw"),
            security_question="?",
            hashed_security_answer=get_password_hash("!"),
            status="ACTIVE",
            role=UserRole.CLIENT,
        )
        db_session.add(other_user)
        await db_session.commit()
        await db_session.refresh(other_user)

        dataset = await dataset_factory(uploaded_by_user_id=other_user.id)
        c = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=dataset.id,
            dataset_name=dataset.title,
            hash_sha256="hash-forbidden",
            certificate_identifier="get-test-2",
            owner_user_id=other_user.id,
        )
        db_session.add(c)
        await db_session.commit()

        response = await client.get(f"/api/v1/certificates/{c.id}", headers=normal_user_token_headers)
        assert response.status_code == 403

    async def test_get_certificate_unauthorized(self, client):
        """GET /certificates/{id} returns 401 without auth."""
        response = await client.get("/api/v1/certificates/1")
        assert response.status_code == 401

    async def test_download_certificate_unauthorized(self, client):
        """GET /certificates/{id}/download returns 401 without auth."""
        response = await client.get("/api/v1/certificates/1/download")
        assert response.status_code == 401

    async def test_list_certificates_invalid_sort_and_filters_returns_400(self, client, normal_user_token_headers):
        """Invalid sort_by or enum filters should return 400/422 Validation Error, not 500."""

        res_sort = await client.get(
            "/api/v1/certificates/",
            params={"sort_by": "invalid_column_name"},
            headers=normal_user_token_headers,
        )
        assert res_sort.status_code in (400, 422)

        res_enum = await client.get(
            "/api/v1/certificates/",
            params={"certificate_type": "DROP_TABLE"},
            headers=normal_user_token_headers,
        )
        assert res_enum.status_code in (400, 422)

    async def test_list_certificates_pagination(self, client, normal_user_token_headers, db_session, dataset_factory):
        """GET /certificates/ respects the `page` and `limit` parameters."""
        from app.models.certificate import Certificate

        dataset = await dataset_factory()

        certs = []
        for i in range(3):
            c = Certificate(
                certificate_type="ANONYMIZATION",
                dataset_id=dataset.id,
                dataset_name=f"Dataset Pag {i}",
                hash_sha256=f"hash-pag-{i}",
                certificate_identifier=f"page-test-{i}",
                owner_user_id=dataset.uploaded_by_user_id,
            )
            certs.append(c)

        db_session.add_all(certs)
        await db_session.commit()

        response = await client.get(
            "/api/v1/certificates/",
            params={"page": 2, "limit": 2},
            headers=normal_user_token_headers,
        )

        assert response.status_code == 200
        data = response.json()

        assert data["total"] >= 3

        assert len(data["items"]) == 1


# Hash & Utility Service Tests


class TestHashServices:
    def test_compute_sha256_streaming(self, tmp_path):
        """Tests that compute_sha256 computes correct hash using chunks."""
        from app.services.hash import compute_sha256

        file_content = b"streaming read test contents for sha256"
        temp_file = tmp_path / "test_file.csv"
        temp_file.write_bytes(file_content)

        expected_hash = hashlib.sha256(file_content).hexdigest()
        computed_hash = compute_sha256(str(temp_file), chunk_size=4)
        assert computed_hash == expected_hash

    def test_compute_sha256_invalid_chunk_size(self):
        from app.services.hash import compute_sha256

        with pytest.raises(ValueError):
            compute_sha256("any_path", chunk_size=0)

    def test_compute_sha256_file_not_found(self):
        from app.services.hash import compute_sha256

        with pytest.raises(FileNotFoundError):
            compute_sha256("/nonexistent/file.csv")

    def test_compute_deletion_hash_deterministic(self):
        """Tests that compute_deletion_hash is deterministic and correct."""

        dataset_id = 42
        ts = datetime(2026, 7, 14, 13, 0, 0, tzinfo=timezone.utc)
        status = "PROCESSED"

        hash1 = compute_deletion_hash(dataset_id, ts, status)
        hash2 = compute_deletion_hash(dataset_id, ts, status)
        assert hash1 == hash2

        expected_raw = f"{dataset_id}:{ts.isoformat()}:{status}"
        expected_hash = hashlib.sha256(expected_raw.encode("utf-8")).hexdigest()
        assert hash1 == expected_hash

        # Test timezone normalization to UTC
        ts_offset = datetime(2026, 7, 14, 10, 0, 0, tzinfo=timezone(timedelta(hours=-3)))
        hash_offset = compute_deletion_hash(dataset_id, ts_offset, status)
        assert hash_offset == hash1

        # Test status enum serialization
        hash_enum = compute_deletion_hash(dataset_id, ts, DatasetStatus.PROCESSED)
        assert hash_enum == hash1

        # Test rejection of naive timestamp
        ts_naive = datetime(2026, 7, 14, 13, 0, 0)
        with pytest.raises(ValueError, match="deletion_timestamp must be timezone-aware"):
            compute_deletion_hash(dataset_id, ts_naive, status)

    def test_self_check_passes(self):
        """Cryptographic self-check: assert SHA-256 works as expected on standard input."""
        test_input = b"hello world"
        expected_digest = "b94d27b9934d3e08a52e52d7da7dabfac484efe37a5380ee9088f7ace2efcde9"

        sha256 = hashlib.sha256()
        sha256.update(test_input)
        digest = sha256.hexdigest()

        assert digest == expected_digest, f"SHA-256 self-check failed: expected {expected_digest}, got {digest}"


class TestCertificatesPostgresIntegration:
    @pytest.mark.asyncio
    async def test_alembic_postgres_migration_integration(self):
        """Verify the Alembic migration on a real Postgres database and round-trip data."""

        # 1. Resolve host
        db_host = "localhost"
        try:
            socket.gethostbyname("postgres")
            db_host = "postgres"
        except socket.gaierror:
            db_host = "127.0.0.1"

        # 2. Check connection to template DB
        db_user = settings.DB_USER
        db_pass = settings.DB_PASSWORD
        try:
            conn = await asyncpg.connect(
                user=db_user,
                password=db_pass,
                host=db_host,
                port=settings.DB_PORT,
                database="postgres",
            )
        except Exception as e:
            pytest.skip(f"Docker PostgreSQL database not accessible at {db_host}: {e}")
            return

        # 3. Create temp DB
        temp_db_name = "frida_migration_test"
        try:
            await conn.execute(f"DROP DATABASE IF EXISTS {temp_db_name} WITH (FORCE)")
            await conn.execute(f"CREATE DATABASE {temp_db_name}")
        finally:
            await conn.close()

        try:
            # 4. Run Alembic upgrade head on temp DB
            env = os.environ.copy()
            env["DB"] = temp_db_name
            env["DB_HOST"] = db_host

            res = subprocess.run(
                ["uv", "run", "alembic", "upgrade", "head"],
                env=env,
                capture_output=True,
                text=True,
            )
            assert res.returncode == 0, f"Alembic migration failed: {res.stderr}\n{res.stdout}"

            # 5. Connect to temp DB and test insertions / FK constraints
            pg_url = f"postgresql+asyncpg://{db_user}:{db_pass}@{db_host}:{settings.DB_PORT}/{temp_db_name}"
            test_engine = create_async_engine(pg_url)
            async_session_pg = async_sessionmaker(test_engine, expire_on_commit=False)

            async with async_session_pg() as session:
                # 5.1 Insert User
                user = User(
                    email="postgres_test@example.com",
                    first_name="Postgres",
                    last_name="Test",
                    hashed_password=get_password_hash("pass"),
                    security_question="Q?",
                    hashed_security_answer=get_password_hash("A"),
                    role=UserRole.CLIENT,
                    status=UserStatus.ACTIVE,
                )
                session.add(user)
                await session.commit()
                await session.refresh(user)

                # 5.2 Insert Dataset
                dataset = Dataset(
                    title="Postgres Integration Dataset",
                    abstract="An integration test dataset for migrations.",
                    description="Integration test.",
                    keywords=["integration", "postgres", "test"],
                    keywords_number=3,
                    owners_number=0,
                    uploaded_by_user_id=user.id,
                    status=DatasetStatus.PROCESSED,
                    file_path="/tmp/test.csv",
                )
                session.add(dataset)
                await session.commit()
                await session.refresh(dataset)

                # 5.3 Insert Certificate (with uppercase enums and validation)
                cert = Certificate(
                    certificate_type=CertificateType.ANONYMIZATION,
                    dataset_id=dataset.id,
                    dataset_name=dataset.title,
                    algorithm="proportional_masking",
                    hash_sha256="abc",
                    owner_user_id=user.id,
                    status=CertificateStatus.COMPLETED,
                )
                session.add(cert)
                await session.commit()
                await session.refresh(cert)

                # Assertions
                assert cert.id is not None
                assert cert.certificate_type == CertificateType.ANONYMIZATION
                assert cert.status == CertificateStatus.COMPLETED

                # 5.4 Test SET NULL behaviour on dataset deletion
                await session.delete(dataset)
                await session.commit()

                # Fetch cert again
                await session.refresh(cert)
                assert cert.dataset_id is None
                assert cert.dataset_name == "Postgres Integration Dataset"

            await test_engine.dispose()

        finally:
            # 6. Cleanup DB
            conn = await asyncpg.connect(
                user=db_user,
                password=db_pass,
                host=db_host,
                port=settings.DB_PORT,
                database="postgres",
            )
            try:
                await conn.execute(f"DROP DATABASE IF EXISTS {temp_db_name} WITH (FORCE)")
            finally:
                await conn.close()


class TestCertificatesByDatasetAPI:
    async def test_group_certificates_by_dataset_success(
        self, client, normal_user_token_headers, db_session, dataset_factory, test_user
    ):
        """Ensure that the certificates are correctly grouped by dataset and that the batch fetch retrieves the keywords."""
        from app.models.certificate import Certificate

        # Dataset 1: Anonimization + Deletion
        ds1 = await dataset_factory(
            title="Dataset Completo", keywords=["k1", "k2", "k3"], anonymization_algorithm="k-anonymity"
        )
        c1_anon = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=ds1.id,
            dataset_name=ds1.title,
            algorithm="k-anonymity",
            hash_sha256="hash1",
            certificate_identifier="grp-1",
            owner_user_id=test_user.id,
        )
        c1_del = Certificate(
            certificate_type="DELETION",
            dataset_id=ds1.id,
            dataset_name=ds1.title,
            hash_sha256="hash2",
            certificate_identifier="grp-2",
            owner_user_id=test_user.id,
        )

        # Dataset 2: Only Anonymization
        ds2 = await dataset_factory(title="Dataset Parcial", keywords=["k4", "k5", "k6"])
        c2_anon = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=ds2.id,
            dataset_name=ds2.title,
            algorithm="dp",
            hash_sha256="hash3",
            certificate_identifier="grp-3",
            owner_user_id=test_user.id,
        )

        db_session.add_all([c1_anon, c1_del, c2_anon])
        await db_session.commit()

        response = await client.get("/api/v1/certificates/by-dataset", headers=normal_user_token_headers)

        assert response.status_code == 200
        data = response.json()

        assert data["total"] == 2
        items = data["items"]

        # A ordenação é alfabética pelo nome do dataset, então "Dataset Completo" vem antes de "Dataset Parcial"
        assert items[0]["dataset_name"] == "Dataset Completo"
        assert items[0]["dataset_keywords"] == ["k1", "k2", "k3"]
        assert items[0]["anonymization_certificate"]["certificate_identifier"] == "grp-1"
        assert items[0]["deletion_certificate"]["certificate_identifier"] == "grp-2"

        assert items[1]["dataset_name"] == "Dataset Parcial"
        assert items[1]["anonymization_certificate"]["certificate_identifier"] == "grp-3"
        assert items[1]["deletion_certificate"] is None

    async def test_group_certificates_handles_orphans(self, client, normal_user_token_headers, db_session, test_user):
        """Garante que certificados cujo dataset foi deletado (dataset_id=None) formam um grupo válido."""
        from app.models.certificate import Certificate

        # Creates a certificate with dataset_id=None to simulate a deleted dataset
        orphan_cert = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=None,
            dataset_name="Dataset Deletado IBGE",
            algorithm="proportional_masking",
            hash_sha256="hash-orphan",
            certificate_identifier="grp-orphan",
            owner_user_id=test_user.id,
        )
        db_session.add(orphan_cert)
        await db_session.commit()

        response = await client.get("/api/v1/certificates/by-dataset", headers=normal_user_token_headers)

        assert response.status_code == 200
        data = response.json()

        assert data["total"] == 1
        item = data["items"][0]

        assert item["dataset_id"] is None
        assert item["dataset_name"] == "Dataset Deletado IBGE"
        assert item["dataset_keywords"] == []  # Keywords vazias para órfãos
        assert item["dataset_algorithm"] == "proportional_masking"  # Pego do próprio certificado
        assert item["anonymization_certificate"]["certificate_identifier"] == "grp-orphan"

    async def test_group_certificates_in_memory_pagination(
        self, client, normal_user_token_headers, db_session, dataset_factory, test_user
    ):
        """Garante que limit e offset cortam a lista de GRUPOS, não a lista crua de certificados."""
        from app.models.certificate import Certificate

        # Vamos criar 3 datasets, cada um com 2 certificados (Total 6 certificados)
        certs = []
        for i in range(3):
            ds = await dataset_factory(title=f"Paginated Dataset {i}")
            certs.append(
                Certificate(
                    certificate_type="ANONYMIZATION",
                    dataset_id=ds.id,
                    dataset_name=ds.title,
                    hash_sha256=f"h-anon-{i}",
                    certificate_identifier=f"pag-anon-{i}",
                    owner_user_id=test_user.id,
                )
            )
            certs.append(
                Certificate(
                    certificate_type="DELETION",
                    dataset_id=ds.id,
                    dataset_name=ds.title,
                    hash_sha256=f"h-del-{i}",
                    certificate_identifier=f"pag-del-{i}",
                    owner_user_id=test_user.id,
                )
            )

        db_session.add_all(certs)
        await db_session.commit()

        # Pedindo limite 2.
        response = await client.get(
            "/api/v1/certificates/by-dataset", params={"limit": 2, "page": 1}, headers=normal_user_token_headers
        )

        assert response.status_code == 200
        data = response.json()

        assert data["total"] == 3  # O total de grupos é 3
        assert len(data["items"]) == 2  # Mas limitamos a 2 grupos nesta página

    async def test_group_certificates_empty_state(self, client, normal_user_token_headers):
        """Garante que a rota não quebra se o usuário não tiver nenhum certificado."""
        response = await client.get("/api/v1/certificates/by-dataset", headers=normal_user_token_headers)
        assert response.status_code == 200
        assert response.json()["total"] == 0
        assert response.json()["items"] == []

    async def test_group_certificates_isolation_between_users(
        self, client, normal_user_token_headers, db_session, dataset_factory, test_user
    ):
        """Garante que um usuário jamais veja os grupos de certificados de outro usuário."""
        from app.models.certificate import Certificate
        from app.models.user import User, UserRole
        from app.core.security import get_password_hash

        # 1. Cria o certificado do usuário logado (test_user)
        ds_logged_user = await dataset_factory(title="Dataset do Usuario Logado", uploaded_by_user_id=test_user.id)
        c_logged = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=ds_logged_user.id,
            dataset_name=ds_logged_user.title,
            hash_sha256="hash-logged",
            certificate_identifier="grp-logged",
            owner_user_id=test_user.id,
        )
        db_session.add(c_logged)

        # 2. Cria um segundo usuário (intruso) e o certificado dele
        intruder = User(
            email="intruder_group@test.com",
            first_name="Intruder",
            last_name="User",
            hashed_password=get_password_hash("pw"),
            security_question="?",
            hashed_security_answer=get_password_hash("!"),
            status="ACTIVE",
            role=UserRole.CLIENT,
        )
        db_session.add(intruder)
        await db_session.commit()
        await db_session.refresh(intruder)

        ds_intruder = await dataset_factory(title="Dataset do Intruso", uploaded_by_user_id=intruder.id)
        c_intruder = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=ds_intruder.id,
            dataset_name=ds_intruder.title,
            hash_sha256="hash-intruder",
            certificate_identifier="grp-intruder",
            owner_user_id=intruder.id,
        )
        db_session.add(c_intruder)
        await db_session.commit()

        # 3. O usuário logado faz a requisição
        response = await client.get("/api/v1/certificates/by-dataset", headers=normal_user_token_headers)

        assert response.status_code == 200
        data = response.json()

        # Só pode retornar 1 grupo (o do usuário logado)
        assert data["total"] == 1
        assert data["items"][0]["dataset_name"] == "Dataset do Usuario Logado"

        # Garante que o identificador do intruso não vazou em nenhum lugar do JSON
        response_text = response.text
        assert "grp-intruder" not in response_text
        assert "Dataset do Intruso" not in response_text

    async def test_group_certificates_exotic_and_html_characters(
        self, client, normal_user_token_headers, db_session, dataset_factory, test_user
    ):
        """
        Garante que o agrupamento em memória (baseado em dicionários Python)
        não quebra com strings maliciosas (HTML) ou caracteres Unicode (emojis/CJK).
        """
        from app.models.certificate import Certificate

        exotic_name = "<h1>XSS</h1> 📊 数据"

        ds = await dataset_factory(title=exotic_name)
        c_anon = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=ds.id,
            dataset_name=ds.title,
            hash_sha256="hash-xss-1",
            certificate_identifier="grp-xss-1",
            owner_user_id=test_user.id,
        )
        c_del = Certificate(
            certificate_type="DELETION",
            dataset_id=ds.id,
            dataset_name=ds.title,
            hash_sha256="hash-xss-2",
            certificate_identifier="grp-xss-2",
            owner_user_id=test_user.id,
        )

        db_session.add_all([c_anon, c_del])
        await db_session.commit()

        response = await client.get("/api/v1/certificates/by-dataset", headers=normal_user_token_headers)

        assert response.status_code == 200
        data = response.json()

        items = data["items"]
        assert len(items) >= 1

        exotic_group = next(item for item in items if item["dataset_id"] == ds.id)

        assert exotic_group["dataset_name"] == "<h1>XSS</h1> 📊 数据"
        assert exotic_group["anonymization_certificate"]["certificate_identifier"] == "grp-xss-1"
        assert exotic_group["deletion_certificate"]["certificate_identifier"] == "grp-xss-2"

    async def test_group_certificates_requires_auth(self, client):
        """GET /by-dataset returns 401 without auth."""
        response = await client.get("/api/v1/certificates/by-dataset")
        assert response.status_code == 401





    async def test_group_certificates_single_orphan_grouping(
        self, client, normal_user_token_headers, db_session, test_user
    ):
        """
    Ensures that an anonymization certificate and a deletion certificate for the SAME deleted dataset (dataset_id=None) are correctly grouped together into a single group in the response.
        """
        from app.models.certificate import Certificate

        c1 = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=None,
            dataset_name="Único Deletado",
            hash_sha256="hash-single-1",
            certificate_identifier="grp-single-1",
            owner_user_id=test_user.id,
        )
        c2 = Certificate(
            certificate_type="DELETION",
            dataset_id=None,
            dataset_name="Único Deletado",
            hash_sha256="hash-single-2",
            certificate_identifier="grp-single-2",
            owner_user_id=test_user.id,
        )

        db_session.add_all([c1, c2])
        await db_session.commit()

        response = await client.get("/api/v1/certificates/by-dataset", headers=normal_user_token_headers)

        assert response.status_code == 200
        data = response.json()

        # Garante que formou exatamente 1 grupo
        assert data["total"] == 1
        items = data["items"]
        
        assert items[0]["dataset_id"] is None
        assert items[0]["dataset_name"] == "Único Deletado"
        assert items[0]["anonymization_certificate"]["certificate_identifier"] == "grp-single-1"
        assert items[0]["deletion_certificate"]["certificate_identifier"] == "grp-single-2"


















    async def test_group_certificates_multiple_orphans_same_name_isolation(
        self, client, normal_user_token_headers, db_session, test_user
    ):
        """
        If the user has TWO different datasets with the EXACT same name, and both are deleted (dataset_id=None), the system must separate them into two distinct groups, avoiding collision and overwriting of orphans.
        """
        from app.models.certificate import Certificate

        # "Dataset" 1 (Deletado) - 2 certificados
        c1_anon = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=None,
            dataset_name="Gêmeo Deletado",
            hash_sha256="hash-1-anon",
            certificate_identifier="grp-1-anon",
            owner_user_id=test_user.id,
        )
        c1_del = Certificate(
            certificate_type="DELETION",
            dataset_id=None,
            dataset_name="Gêmeo Deletado",
            hash_sha256="hash-1-del",
            certificate_identifier="grp-1-del",
            owner_user_id=test_user.id,
        )

        # "Dataset" 2 (Deletado) - Também chamado "Gêmeo Deletado"
        c2_anon = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=None,
            dataset_name="Gêmeo Deletado",
            hash_sha256="hash-2-anon",
            certificate_identifier="grp-2-anon",
            owner_user_id=test_user.id,
        )
        c2_del = Certificate(
            certificate_type="DELETION",
            dataset_id=None,
            dataset_name="Gêmeo Deletado",
            hash_sha256="hash-2-del",
            certificate_identifier="grp-2-del",
            owner_user_id=test_user.id,
        )

        db_session.add_all([c1_anon, c1_del, c2_anon, c2_del])
        await db_session.commit()

        response = await client.get("/api/v1/certificates/by-dataset", headers=normal_user_token_headers)

        assert response.status_code == 200
        data = response.json()

        # O assert fundamental: Agora o sistema entende a diferença e devolve 2 grupos!
        assert data["total"] == 2
        items = data["items"]
        assert len(items) == 2

        # Confirma que ambos os grupos são órfãos e têm o mesmo nome
        assert items[0]["dataset_name"] == "Gêmeo Deletado"
        assert items[1]["dataset_name"] == "Gêmeo Deletado"
        assert items[0]["dataset_id"] is None
        assert items[1]["dataset_id"] is None





























    async def test_group_certificates_full_lifecycle(
        self, client, normal_user_token_headers, db_session, dataset_factory, test_user
    ):
        """
        Tests the complete lifecycle of a dataset and its certificates:
        1. Dataset is created (without certificates)
        2. Anonymization Certificate is generated
        3. Deletion Certificate is generated
        4. Dataset is deleted (Certificates become orphaned)
        """
        from app.models.certificate import Certificate
        from sqlalchemy import text

        # Enables strict Foreign Key enforcement in the in-memory SQLite database
        # so that ON DELETE SET NULL works correctly during the test.
        await db_session.execute(text("PRAGMA foreign_keys=ON"))

        # =====================================================================
        # PHASE 1: Dataset is created without certificates
        # =====================================================================
        ds = await dataset_factory(
            title="Lifecycle Dataset",
            keywords=["life", "cycle", "test"],
            anonymization_algorithm="differential_privacy",
        )

        response1 = await client.get("/api/v1/certificates/by-dataset", headers=normal_user_token_headers)
        assert response1.status_code == 200
        # This endpoint returns certificate groups. If there are no certificates,
        # the dataset should not appear here.
        assert response1.json()["total"] == 0

        # =====================================================================
        # PHASE 2: Anonymization Certificate is added
        # =====================================================================
        c_anon = Certificate(
            certificate_type="ANONYMIZATION",
            dataset_id=ds.id,
            dataset_name=ds.title,
            algorithm=ds.anonymization_algorithm,
            hash_sha256="hash-anon-life",
            certificate_identifier="cert-anon-life",
            owner_user_id=test_user.id,
        )
        db_session.add(c_anon)
        await db_session.commit()

        response2 = await client.get("/api/v1/certificates/by-dataset", headers=normal_user_token_headers)
        data2 = response2.json()
        assert data2["total"] == 1

        item2 = data2["items"][0]
        assert item2["dataset_name"] == "Lifecycle Dataset"
        assert item2["dataset_keywords"] == ["life", "cycle", "test"]
        assert item2["anonymization_certificate"]["certificate_identifier"] == "cert-anon-life"
        assert item2["deletion_certificate"] is None  # Deletion certificate does not exist yet

        # =====================================================================
        # PHASE 3: Deletion Certificate is added
        # =====================================================================
        c_del = Certificate(
            certificate_type="DELETION",
            dataset_id=ds.id,
            dataset_name=ds.title,
            algorithm=None,
            hash_sha256="hash-del-life",
            certificate_identifier="cert-del-life",
            owner_user_id=test_user.id,
        )
        db_session.add(c_del)
        await db_session.commit()

        response3 = await client.get("/api/v1/certificates/by-dataset", headers=normal_user_token_headers)
        data3 = response3.json()

        assert data3["total"] == 1  # Still only one certificate group
        item3 = data3["items"][0]
        assert item3["dataset_id"] == ds.id
        assert item3["anonymization_certificate"]["certificate_identifier"] == "cert-anon-life"
        assert item3["deletion_certificate"]["certificate_identifier"] == "cert-del-life"

        # =====================================================================
        # PHASE 4: The original dataset is deleted
        # =====================================================================
        await db_session.delete(ds)
        await db_session.commit()

        response4 = await client.get("/api/v1/certificates/by-dataset", headers=normal_user_token_headers)
        data4 = response4.json()

        assert data4["total"] == 1  # The certificate group survives dataset deletion
        item4 = data4["items"][0]

        # Critical orphan-state validations
        assert item4["dataset_id"] is None  # Confirms ON DELETE SET NULL worked
        assert item4["dataset_name"] == "Lifecycle Dataset"  # Name persisted in the certificates
        assert item4["dataset_keywords"] == []  # Keywords were deleted along with the dataset
        assert item4["dataset_algorithm"] == "differential_privacy"  # Algorithm persisted

        assert item4["anonymization_certificate"]["certificate_identifier"] == "cert-anon-life"
        assert item4["deletion_certificate"]["certificate_identifier"] == "cert-del-life"





    async def test_group_certificates_filter_by_dataset_name_partial(
        self, client, normal_user_token_headers, db_session, dataset_factory, test_user
    ):
        """Garante que o filtro dataset_name aceita buscas parciais e case-insensitive."""
        from app.models.certificate import Certificate

        # Cria 3 datasets, dois com "Financeiro" no nome e um sem
        ds1 = await dataset_factory(title="Relatório Financeiro 2026", uploaded_by_user_id=test_user.id)
        ds2 = await dataset_factory(title="Dados financeiros brutos", uploaded_by_user_id=test_user.id)
        ds3 = await dataset_factory(title="Censo Demográfico", uploaded_by_user_id=test_user.id)

        certs = [
            Certificate(certificate_type="ANONYMIZATION", dataset_id=ds1.id, dataset_name=ds1.title, algorithm="dp", hash_sha256="h1", certificate_identifier="c1", owner_user_id=test_user.id),
            Certificate(certificate_type="ANONYMIZATION", dataset_id=ds2.id, dataset_name=ds2.title, algorithm="dp", hash_sha256="h2", certificate_identifier="c2", owner_user_id=test_user.id),
            Certificate(certificate_type="ANONYMIZATION", dataset_id=ds3.id, dataset_name=ds3.title, algorithm="dp", hash_sha256="h3", certificate_identifier="c3", owner_user_id=test_user.id),
        ]
        db_session.add_all(certs)
        await db_session.commit()

        # O Marcello digita "financeiro" minúsculo e pela metade
        response = await client.get(
            "/api/v1/certificates/by-dataset",
            params={"dataset_name": "financeiro"},
            headers=normal_user_token_headers
        )

        assert response.status_code == 200
        data = response.json()

        # Deve encontrar apenas os 2 datasets relacionados a financeiro
        assert data["total"] == 2
        returned_names = [item["dataset_name"] for item in data["items"]]
        assert "Relatório Financeiro 2026" in returned_names
        assert "Dados financeiros brutos" in returned_names
        assert "Censo Demográfico" not in returned_names


    async def test_group_certificates_order_by_dataset_name_desc(
        self, client, normal_user_token_headers, db_session, dataset_factory, test_user
    ):
        """Garante que o Front-end consegue ordenar os grupos de forma descendente."""
        from app.models.certificate import Certificate

        ds_a = await dataset_factory(title="Alfa Dataset", uploaded_by_user_id=test_user.id)
        ds_b = await dataset_factory(title="Beta Dataset", uploaded_by_user_id=test_user.id)
        ds_c = await dataset_factory(title="Zeta Dataset", uploaded_by_user_id=test_user.id)

        certs = [
            Certificate(certificate_type="ANONYMIZATION", dataset_id=ds_a.id, dataset_name=ds_a.title, algorithm="dp", hash_sha256="hA", certificate_identifier="cA", owner_user_id=test_user.id),
            Certificate(certificate_type="ANONYMIZATION", dataset_id=ds_b.id, dataset_name=ds_b.title, algorithm="dp", hash_sha256="hB", certificate_identifier="cB", owner_user_id=test_user.id),
            Certificate(certificate_type="ANONYMIZATION", dataset_id=ds_c.id, dataset_name=ds_c.title, algorithm="dp", hash_sha256="hC", certificate_identifier="cC", owner_user_id=test_user.id),
        ]
        db_session.add_all(certs)
        await db_session.commit()

        # O Marcello clica na setinha da tabela para ordenar por nome DECRESCENTE (Z -> A)
        response = await client.get(
            "/api/v1/certificates/by-dataset",
            params={"order_by": "dataset_name", "order": "desc"},
            headers=normal_user_token_headers
        )

        assert response.status_code == 200
        data = response.json()

        assert data["total"] == 3
        items = data["items"]

        # A ordem precisa ser exatamente Zeta, Beta, Alfa
        assert items[0]["dataset_name"] == "Zeta Dataset"
        assert items[1]["dataset_name"] == "Beta Dataset"
        assert items[2]["dataset_name"] == "Alfa Dataset"