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
