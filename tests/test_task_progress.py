"""
Tests for task progress tracking during anonymization.
Verifies that progress and stage metadata are written and readable
through the task status and active-task endpoints.
"""

import json
import os
from unittest.mock import patch

import pytest

from app.models.background_task import BackgroundTask, TaskStatus
from app.services.timing import JobTiming


@pytest.fixture
def mock_celery():
    """Prevent Celery from trying to connect to Redis during tests."""
    with patch("app.services.anonymization.AnonymizationService._dispatch_chain"):
        yield


@pytest.fixture
def small_csv():
    """Minimal valid CSV for upload."""
    return b"name,age\nAlice,30\nBob,40\n"


# ── Progress writes ──────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_background_task_created_with_progress_zero(
    client,
    test_user,
    db_dataset,
    normal_user_token_headers,
    small_csv,
    mock_celery,
):
    """Submit anonymization → check task has progress=0 and stage=queued."""
    resp = await client.post(
        f"/api/v1/anonymization/{db_dataset.id}/proportional",
        files={"file": ("test.csv", small_csv, "text/csv")},
        data={"columns": ["name"], "alpha": "0.5"},
        headers=normal_user_token_headers,
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "task_id" in body

    # Read the task via the status endpoint
    task_resp = await client.get(
        f"/api/v1/tasks/{body['task_id']}",
        headers=normal_user_token_headers,
    )
    assert task_resp.status_code == 200
    task_data = task_resp.json()

    assert task_data["status"] == "PENDING"
    assert "meta_data" in task_data
    assert task_data["meta_data"]["progress"] == 0
    assert task_data["meta_data"]["stage"] == "queued"
    assert task_data["meta_data"]["dataset_id"] == db_dataset.id


# ── Progress updates ─────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_task_progress_updates_persist(
    client,
    test_user,
    db_dataset,
    normal_user_token_headers,
    small_csv,
    mock_celery,
):
    """Submit → simulate Celery progress writes → verify via API."""
    resp = await client.post(
        f"/api/v1/anonymization/{db_dataset.id}/proportional",
        files={"file": ("test.csv", small_csv, "text/csv")},
        data={"columns": ["name"], "alpha": "0.5"},
        headers=normal_user_token_headers,
    )
    assert resp.status_code == 200
    task_id = resp.json()["task_id"]

    # Use the test's database session factory from conftest
    from sqlalchemy import select

    from tests.conftest import async_session_test

    async def write_progress(progress, stage):
        async with async_session_test() as session:
            result = await session.execute(select(BackgroundTask).where(BackgroundTask.task_id == task_id))
            task = result.scalar_one()
            meta = dict(task.meta_data or {})
            meta["progress"] = progress
            meta["stage"] = stage
            task.meta_data = meta
            task.status = TaskStatus.PROCESSING.value
            await session.commit()

    # Stage 1: validating
    await write_progress(5, "validating")
    r = await client.get(f"/api/v1/tasks/{task_id}", headers=normal_user_token_headers)
    assert r.json()["meta_data"]["progress"] == 5
    assert r.json()["meta_data"]["stage"] == "validating"

    # Stage 2: processing
    await write_progress(25, "processing")
    r = await client.get(f"/api/v1/tasks/{task_id}", headers=normal_user_token_headers)
    assert r.json()["meta_data"]["progress"] == 25

    # Stage 3: anonymizing
    await write_progress(40, "anonymizing")
    r = await client.get(f"/api/v1/tasks/{task_id}", headers=normal_user_token_headers)
    assert r.json()["meta_data"]["stage"] == "anonymizing"

    # Stage 4: saving
    await write_progress(90, "saving")
    r = await client.get(f"/api/v1/tasks/{task_id}", headers=normal_user_token_headers)
    assert r.json()["meta_data"]["progress"] == 90

    # Stage 5: complete
    await write_progress(100, "complete")
    r = await client.get(f"/api/v1/tasks/{task_id}", headers=normal_user_token_headers)
    assert r.json()["meta_data"]["progress"] == 100
    assert r.json()["meta_data"]["stage"] == "complete"


# ── Active task endpoint ─────────────────────────────────────────────


@pytest.mark.asyncio
async def test_active_task_for_dataset(
    client,
    test_user,
    db_dataset,
    normal_user_token_headers,
    small_csv,
    mock_celery,
):
    """Submit → active-task endpoint returns the task_id."""
    resp = await client.post(
        f"/api/v1/anonymization/{db_dataset.id}/proportional",
        files={"file": ("test.csv", small_csv, "text/csv")},
        data={"columns": ["name"], "alpha": "0.5"},
        headers=normal_user_token_headers,
    )
    assert resp.status_code == 200
    task_id = resp.json()["task_id"]

    # Query active task
    r = await client.get(
        f"/api/v1/datasets/{db_dataset.id}/active-task",
        headers=normal_user_token_headers,
    )
    assert r.status_code == 200
    data = r.json()
    assert data["task_id"] == task_id
    assert data["status"] == "PENDING"


@pytest.mark.asyncio
async def test_active_task_none_for_clean_dataset(
    client,
    db_dataset,
    normal_user_token_headers,
):
    """Dataset with no active task → returns task_id: null."""
    r = await client.get(
        f"/api/v1/datasets/{db_dataset.id}/active-task",
        headers=normal_user_token_headers,
    )
    assert r.status_code == 200
    assert r.json()["task_id"] is None


# ── Access control ───────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_task_status_requires_auth(client):
    """Unauthenticated requests are rejected."""
    r = await client.get("/api/v1/tasks/fake-id")
    assert r.status_code == 401


def test_failed_timing_keeps_phase_and_correlated_json_logs():
    timing = JobTiming("job-123", 42)
    timing.data.update({"algorithm": "differential_privacy", "params": {"epsilon": 1.0}})

    with patch("app.services.timing.logger.info") as log:
        with pytest.raises(RuntimeError), timing.phase("anonymization"):
            raise RuntimeError("processing failed")
        timing.finish("failure")

    phase = timing.data["phases"]["anonymization"]
    assert phase["outcome"] == "failure"
    assert phase["start"] <= phase["end"]
    assert phase["duration_ms"] >= 0
    assert timing.data["outcome"] == "failure"
    assert abs(timing.data["duration_ms"] - phase["duration_ms"] - timing.data["overhead_ms"]) < 0.01

    events = [json.loads(call.args[0]) for call in log.call_args_list]
    assert {event["event"] for event in events} == {"phase_finished", "job_finished"}
    assert all(event["job_id"] == "job-123" and event["dataset_id"] == 42 for event in events)
    assert all(event["params"] == {"epsilon": 1.0} for event in events)


def test_timing_accumulates_streaming_phase_before_rounding():
    timing = JobTiming("job-123", 42)
    start = "2026-09-19T00:00:00+00:00"
    end = "2026-09-19T00:00:01+00:00"

    for _ in range(3):
        timing.record("validation_parsing", start, end, 0.0006)

    assert timing.data["phases"]["validation_parsing"]["duration_ms"] == 0.002


def test_timing_records_rss_for_each_phase():
    timing = JobTiming("job-123", 42)

    with patch("app.services.timing.current_rss_bytes", side_effect=[1_000, 1_256]), timing.phase("anonymization"):
        pass

    phase = timing.data["phases"]["anonymization"]
    assert phase["rss_measurements"] == [
        {"process_id": os.getpid(), "rss_start_bytes": 1_000, "rss_end_bytes": 1_256, "rss_delta_bytes": 256}
    ]
