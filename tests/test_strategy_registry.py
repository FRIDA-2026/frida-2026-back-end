import os
import subprocess
import sys

import pytest

from app.services.anonymization import AnonymizationService
from app.tasks.dataset import MaskingRegistry as WorkerMaskingRegistry

EXPECTED_ALGORITHMS = {"proportional", "structure_aware", "k_anonymity", "differential_privacy", "df_gauss"}


def test_anonymization_service_lists_all_algorithms():
    """Importing only the service should populate the registry."""
    names = {a["name"] for a in AnonymizationService.get_algorithms()}
    assert names == EXPECTED_ALGORITHMS


def test_algorithms_metadata_is_complete():
    """Every algorithm must expose the metadata the frontend uses."""
    algorithms = {a["name"]: a for a in AnonymizationService.get_algorithms()}
    for name in EXPECTED_ALGORITHMS:
        algo = algorithms[name]
        assert "display_name" in algo, f"{name} missing display_name"
        assert "description" in algo, f"{name} missing description"
        assert "params" in algo, f"{name} missing params"
        assert isinstance(algo["params"], list), f"{name} params should be a list"


def test_worker_task_registry_is_populated():
    """Celery workers import the task module; its registry must also be populated."""
    names = {a["name"] for a in WorkerMaskingRegistry.list_all()}
    assert names == EXPECTED_ALGORITHMS


def test_fresh_interpreter_registry_is_populated():
    """
    Regression test: in a brand-new Python process, importing only the service
    must still populate the registry. If the import path is reverted to
    `app.services.strategies.base`, this will fail because the concrete strategy
    modules are never imported and their decorators never run.
    """
    code = (
        "from app.services.anonymization import AnonymizationService; "
        "print(sorted(a['name'] for a in AnonymizationService.get_algorithms()))"
    )
    env = {
        **os.environ,
        "ACCESS_TOKEN_SECRET_KEY": "secret",
        "REFRESH_TOKEN_SECRET_KEY": "secret",
        "EMAIL_TOKEN_SECRET_KEY": "secret",
        "DB": "frida",
        "DB_USER": "frida",
        "DB_PASSWORD": "frida",
        "DB_HOST": "localhost",
        "CELERY_BROKER_URL": "amqp://guest:guest@localhost:5672//",
        "CELERY_RESULT_BACKEND": "redis://localhost:6379/0",
        "REDIS_URL": "redis://localhost:6379/0",
    }
    result = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, f"fresh interpreter import failed:\n{result.stderr}"
    output = result.stdout.strip()
    for name in EXPECTED_ALGORITHMS:
        assert name in output, f"{name} missing from fresh interpreter output: {output}"


@pytest.mark.asyncio
async def test_list_algorithms_endpoint_returns_all(client, normal_user_token_headers):
    """The endpoint returns every algorithm with complete metadata."""
    response = await client.get("/api/v1/anonymization/algorithms", headers=normal_user_token_headers)
    assert response.status_code == 200

    data = response.json()
    names = {a["name"] for a in data}
    assert names == EXPECTED_ALGORITHMS

    for algo in data:
        assert "display_name" in algo
        assert "description" in algo
        assert "params" in algo
