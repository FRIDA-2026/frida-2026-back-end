"""
Unit and integration tests for server.py (FastAPI application).
"""

import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from server import app
from starlette.testclient import TestClient


class TestServerAPI(unittest.TestCase):
    def setUp(self):
        self.decider = Mock(calibration_loaded=True, calibration_dir="models/test")
        patcher = patch("server.get_decider", return_value=self.decider)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_health_endpoint(self):
        """Verifies GET /health returns 200 OK and valid status."""
        with TestClient(app) as client:
            response = client.get("/health")
            self.assertEqual(response.status_code, 200)
            data = response.json()
            self.assertEqual(data["status"], "healthy")
            self.assertEqual(data["service"], "laya-anonymization-decider")
            self.assertIn("laya_version", data)
            self.assertIn("vegaml_version", data)
            self.assertIs(data["calibration_loaded"], True)

    def test_unavailable_calibration(self):
        uncalibrated = SimpleNamespace(calibration_loaded=False, calibration_dir="models/missing")
        with patch("server.get_decider", return_value=uncalibrated), TestClient(app) as client:
            health = client.get("/health")
            self.assertEqual(health.status_code, 503)
            self.assertEqual(health.json()["status"], "degraded")
            with patch.dict(os.environ, {"LAYA_API_KEY": ""}):
                decision = client.post("/v1/anonymization/decide-column", json={"dataset": {}, "column": {}})
                self.assertEqual(decision.status_code, 503)
                dataset = client.post("/v1/anonymization/evaluate-dataset", json={"columns": [{"name": "cpf"}]})
                self.assertEqual(dataset.status_code, 503)

    def test_api_key_auth(self):
        """Verifies 401 Unauthorized when LAYA_API_KEY is configured and missing."""
        with patch.dict(os.environ, {"LAYA_API_KEY": "test-secret-key"}), TestClient(app) as client:
            for headers in ({}, {"X-API-Key": "wrong-key"}):
                response = client.post(
                    "/v1/anonymization/decide-column",
                    headers=headers,
                    json={"dataset": {}, "column": {}},
                )
                self.assertEqual(response.status_code, 401)

        self.decider.predict_column.assert_not_called()

    def test_evaluate_dataset_forwards_request_and_returns_decisions(self):
        decision = {"column_name": "cpf", "should_anonymize": True, "route": "auto"}
        self.decider.predict_dataset.return_value = {"columns_decisions": [decision]}
        payload = {
            "dataset_id": "42",
            "dataset_name": "Sintético",
            "num_rows": 2,
            "num_cols": 4,
            "columns": [{"name": "cpf", "detectors": {"cpf": True}}],
            "threshold": 0.8,
            "drop_semantic_type": True,
        }

        with patch.dict(os.environ, {"LAYA_API_KEY": "test-secret-key"}), TestClient(app) as client:
            response = client.post(
                "/v1/anonymization/evaluate-dataset",
                headers={"X-API-Key": "test-secret-key"},
                json=payload,
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"columns_decisions": [decision]})
        self.decider.predict_dataset.assert_called_once_with(
            dataset_payload={**payload, "domain": None, "purpose": None},
            threshold=0.8,
            drop_semantic_type=True,
        )

    def test_predictor_failure_returns_http_error(self):
        self.decider.predict_dataset.side_effect = ValueError("Invalid prediction")
        with patch.dict(os.environ, {"LAYA_API_KEY": ""}), TestClient(app) as client:
            response = client.post("/v1/anonymization/evaluate-dataset", json={"columns": [{"name": "cpf"}]})
        self.assertEqual(response.status_code, 500)


if __name__ == "__main__":
    unittest.main()
