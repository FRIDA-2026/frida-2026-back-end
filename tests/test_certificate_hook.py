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

    certificate_tasks._dispatch_certificate_email(
        SimpleNamespace(id=1, status=CertificateStatus.FAILURE)
    )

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

    certificate_tasks._dispatch_certificate_email(
        SimpleNamespace(id=42, status=CertificateStatus.COMPLETED)
    )

    assert len(dispatched) == 1
    assert dispatched[0]["args"] == [42]
    # The workers only consume their own queues; an unrouted task would sit in
    # the default queue that nobody listens to.
    assert dispatched[0]["queue"] == certificate_tasks.EMAIL_QUEUE
