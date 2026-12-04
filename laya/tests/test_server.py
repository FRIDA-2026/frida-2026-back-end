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
        key = patch.dict(os.environ, {"LAYA_API_KEY": "test-secret-key"})
        key.start()
        self.addCleanup(key.stop)
        self.headers = {"X-API-Key": "test-secret-key"}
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
            self.assertNotIn("calibration_dir", data)
            self.assertIs(data["calibration_loaded"], True)

    def test_unavailable_calibration(self):
        uncalibrated = SimpleNamespace(calibration_loaded=False, calibration_dir="models/missing")
        with patch("server.get_decider", return_value=uncalibrated), TestClient(app) as client:
            health = client.get("/health")
            self.assertEqual(health.status_code, 503)
            self.assertEqual(health.json()["status"], "degraded")
            for endpoint, payload in self.inference_requests():
                response = client.post(endpoint, headers=self.headers, json=payload)
                self.assertEqual(response.status_code, 503)

    @staticmethod
    def inference_requests():
        return [
            ("/v1/anonymization/decide-column", {"dataset": {}, "column": {}}),
            ("/v1/anonymization/evaluate-dataset", {"columns": [{"name": "cpf"}]}),
        ]

    def test_api_key_auth(self):
        with TestClient(app) as client:
            for endpoint, payload in self.inference_requests():
                for headers in ({}, {"X-API-Key": "wrong-key"}):
                    with self.subTest(endpoint=endpoint, headers=headers):
                        response = client.post(endpoint, headers=headers, json=payload)
                        self.assertEqual(response.status_code, 401)

        self.decider.predict_column.assert_not_called()
        self.decider.predict_dataset.assert_not_called()

    def test_missing_server_key_fails_closed(self):
        with patch.dict(os.environ, {"LAYA_API_KEY": ""}), TestClient(app) as client:
            self.assertEqual(client.get("/health").status_code, 503)
            for endpoint, payload in self.inference_requests():
                response = client.post(endpoint, headers=self.headers, json=payload)
                self.assertEqual(response.status_code, 503)

        self.decider.predict_column.assert_not_called()
        self.decider.predict_dataset.assert_not_called()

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
        self.decider.predict_dataset.side_effect = ValueError("sensitive example")
        self.decider.predict_column.side_effect = ValueError("sensitive example")
        with TestClient(app) as client, self.assertLogs("server", level="ERROR") as logs:
            for endpoint, payload in self.inference_requests():
                response = client.post(endpoint, headers=self.headers, json=payload)
                self.assertEqual(response.status_code, 500)
                self.assertEqual(response.json(), {"detail": "Inference failed."})
        self.assertNotIn("sensitive example", "\n".join(logs.output))

    def test_invalid_request_does_not_echo_input(self):
        with TestClient(app) as client:
            response = client.post(
                "/v1/anonymization/evaluate-dataset",
                headers=self.headers,
                json={"columns": "sensitive example"},
            )
        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json(), {"detail": "Invalid request body."})


if __name__ == "__main__":
    unittest.main()
