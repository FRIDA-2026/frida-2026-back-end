import logging

import pytest


def test_certificate_failure_never_reaches_the_pipeline(monkeypatch, caplog):
    """By the time a certificate is issued the anonymization is already
    committed. A certificate failure must stay a certificate failure: the task
    that called us has succeeded and must remain succeeded."""
    from app.tasks import certificate as certificate_tasks

    async def _explode(dataset_id):
        raise RuntimeError("database on fire")

    monkeypatch.setattr(certificate_tasks, "_issue_certificate", _explode)

    with caplog.at_level(logging.ERROR):
        certificate_tasks.generate_certificate_for_dataset(42)  # must not raise

    assert "42" in caplog.text
    assert "database on fire" in caplog.text


def test_bridge_runs_the_service_and_returns_its_certificate(monkeypatch):
    """The happy path still has to reach the service."""
    from app.tasks import certificate as certificate_tasks

    seen = {}

    async def _record(dataset_id):
        seen["dataset_id"] = dataset_id

    monkeypatch.setattr(certificate_tasks, "_issue_certificate", _record)

    certificate_tasks.generate_certificate_for_dataset(7)

    assert seen == {"dataset_id": 7}


# ── Owner notification ───────────────────────────────────────────────────────


def test_email_task_asks_for_retry_when_delivery_fails(monkeypatch):
    """EmailService swallows SMTP errors and reports them as False. A task that
    ignored that return would report success having sent nothing."""
    from app.tasks import certificate as certificate_tasks

    async def _delivery_failed(certificate_id):
        return False

    monkeypatch.setattr(certificate_tasks, "_deliver_certificate_email", _delivery_failed)

    # Outside a worker, self.retry() re-raises the exception it was handed.
    with pytest.raises(RuntimeError):
        certificate_tasks.send_certificate_email_task(1)


def test_email_task_does_not_retry_when_there_is_nothing_to_send(monkeypatch):
    """A certificate with no PDF, or an unconfigured mailer, are facts rather than
    transient failures: retrying them only buys noise."""
    from app.tasks import certificate as certificate_tasks

    async def _nothing_to_send(certificate_id):
        return None

    monkeypatch.setattr(certificate_tasks, "_deliver_certificate_email", _nothing_to_send)

    certificate_tasks.send_certificate_email_task(1)  # must not raise


def test_email_task_is_quiet_when_delivered(monkeypatch):
    from app.tasks import certificate as certificate_tasks

    async def _delivered(certificate_id):
        return True

    monkeypatch.setattr(certificate_tasks, "_deliver_certificate_email", _delivered)

    certificate_tasks.send_certificate_email_task(1)  # must not raise


async def test_delivery_is_skipped_when_the_pdf_is_gone(monkeypatch, tmp_path):
    """A PDF that vanished from disk won't come back, so this is a fact rather
    than a transient failure: attaching it would raise and burn three retries."""
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.security import get_password_hash
    from app.models.base import BaseModel
    from app.models.certificate import Certificate
    from app.models.user import User, UserRole, UserStatus
    from app.services.email import EmailService
    from app.tasks import certificate as certificate_tasks

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'certs.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)

    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        owner = User(
            email="dono@test.com",
            first_name="Dono",
            last_name="Teste",
            hashed_password=get_password_hash("pw"),
            security_question="q",
            hashed_security_answer=get_password_hash("a"),
            status=UserStatus.ACTIVE,
            role=UserRole.CLIENT,
        )
        db.add(owner)
        await db.commit()
        await db.refresh(owner)
        db.add(
            Certificate(
                id=1,
                certificate_type="ANONYMIZATION",
                dataset_name="Censo 2026",
                hash_sha256="a" * 64,
                certificate_identifier="gone-pdf",
                pdf_path=str(tmp_path / "deleted_by_something_else.pdf"),  # never written
                owner_user_id=owner.id,
            )
        )
        await db.commit()
    await engine.dispose()

    monkeypatch.setattr(EmailService, "_is_configured", staticmethod(lambda: True))
    monkeypatch.setattr(
        certificate_tasks,
        "create_async_engine",
        lambda *a, **kw: create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'certs.db'}"),
    )

    assert await certificate_tasks._deliver_certificate_email(1) is None


async def test_delivery_is_skipped_when_email_is_not_configured(monkeypatch):
    """The mailer check comes before the database: an unconfigured environment
    must not pay for a connection to discover it has nothing to do."""
    from app.services.email import EmailService
    from app.tasks import certificate as certificate_tasks

    monkeypatch.setattr(EmailService, "_is_configured", staticmethod(lambda: False))

    assert await certificate_tasks._deliver_certificate_email(1) is None


def test_failed_certificate_gets_no_email(monkeypatch):
    """A FAILURE certificate has no PDF, so there is nothing to attach."""
    from types import SimpleNamespace

    from app.models.certificate import CertificateStatus
    from app.tasks import certificate as certificate_tasks

    dispatched = []
    monkeypatch.setattr(
        certificate_tasks.send_certificate_email_task,
        "apply_async",
        lambda *a, **kw: dispatched.append((a, kw)),
    )

    certificate_tasks._dispatch_certificate_email(SimpleNamespace(id=1, status=CertificateStatus.FAILURE))

    assert dispatched == []


def test_completed_certificate_is_queued_for_delivery(monkeypatch):
    from types import SimpleNamespace

    from app.models.certificate import CertificateStatus
    from app.tasks import certificate as certificate_tasks

    dispatched = []
    monkeypatch.setattr(
        certificate_tasks.send_certificate_email_task,
        "apply_async",
        lambda *a, **kw: dispatched.append(kw),
    )

    certificate_tasks._dispatch_certificate_email(SimpleNamespace(id=42, status=CertificateStatus.COMPLETED))

    assert len(dispatched) == 1
    assert dispatched[0]["args"] == [42]
    # The workers only consume their own queues; an unrouted task would sit in
    # the default queue that nobody listens to.
    assert dispatched[0]["queue"] == certificate_tasks.EMAIL_QUEUE


async def test_anonymization_notification_still_reaches_the_real_mailer(monkeypatch, tmp_path):
    """Deletion certificates share this task, so the anonymization branch has to
    keep working through the real EmailService rather than a stand-in: signatures
    drifting apart would only surface as a TypeError swallowed by the retry loop."""
    from unittest.mock import AsyncMock, MagicMock, patch

    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.security import get_password_hash
    from app.models.base import BaseModel
    from app.models.certificate import Certificate, CertificateType
    from app.models.user import User, UserRole, UserStatus
    from app.services.email import EmailService
    from app.tasks import certificate as certificate_tasks

    pdf = tmp_path / "certificate_abc.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")

    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'anon.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(BaseModel.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as db:
        owner = User(
            email="dono@test.com",
            first_name="Ana",
            last_name="Silva",
            hashed_password=get_password_hash("pw"),
            security_question="q",
            hashed_security_answer=get_password_hash("a"),
            status=UserStatus.ACTIVE,
            role=UserRole.CLIENT,
        )
        db.add(owner)
        await db.commit()
        await db.refresh(owner)
        db.add(
            Certificate(
                id=1,
                certificate_type=CertificateType.ANONYMIZATION,
                dataset_id=None,
                dataset_name="Censo 2026",
                algorithm="k_anonymity",
                hash_sha256="a" * 64,
                certificate_identifier="cert-anon-1",
                pdf_path=str(pdf),
                owner_user_id=owner.id,
            )
        )
        await db.commit()
    await engine.dispose()

    monkeypatch.setattr(EmailService, "_is_configured", staticmethod(lambda: True))
    monkeypatch.setattr(
        certificate_tasks,
        "create_async_engine",
        lambda *a, **kw: create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'anon.db'}"),
    )

    with patch("app.services.email.settings") as mail_settings, patch("app.services.email.FastMail") as fastmail:
        mail_settings.MAIL_SERVER = "smtp.test.com"
        mail_settings.MAIL_USERNAME = "user"
        mail_settings.MAIL_PASSWORD = "pass"
        mail_settings.MAIL_FROM = "from@test.com"
        mail_settings.MAIL_PORT = 587
        mail_settings.MAIL_FROM_NAME = "Test"
        mail_settings.MAIL_STARTTLS = True
        mail_settings.MAIL_SSL_TLS = False
        mail_settings.USE_CREDENTIALS = True
        mail_settings.VALIDATE_CERTS = True

        instance = MagicMock()
        instance.send_message = AsyncMock(return_value=None)
        fastmail.return_value = instance

        assert await certificate_tasks._deliver_certificate_email(1) is True

    message = instance.send_message.call_args.args[0]
    assert "anonymization" in message.subject.lower()
    assert message.attachments
