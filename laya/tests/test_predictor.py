"""Contract tests for anonymization decisions using a deterministic agent."""

import unittest
from unittest.mock import Mock, patch

from src.predictor import AnonymizationDecider


class TestPredictor(unittest.TestCase):
    def setUp(self):
        self.agent = Mock()
        with patch("src.predictor.laya.Agent", return_value=self.agent):
            self.decider = AnonymizationDecider(calibration_dir="unused-test-calibration")

    def test_batch_preserves_order_and_routing(self):
        self.agent.predict_batch.side_effect = [
            [{"answers": {"should_anonymize": {"noul": 0.5, "route": "review", "abstain": True}}}],
            [{"answers": {"should_anonymize": {"noul": 0.49, "route": "auto"}}}],
        ]
        result = self.decider.predict_dataset(
            {"columns": [{"name": "cpf"}, {"name": "total_linhas"}]}, threshold=0.5, batch_size=1
        )

        self.assertEqual(result["total_columns"], 2)
        self.assertEqual(result["anonymize_columns_count"], 1)
        self.assertEqual(result["keep_columns_count"], 1)
        self.assertEqual(result["review_route_count"], 1)
        cpf, total = result["columns_decisions"]
        self.assertEqual((cpf["column_name"], cpf["route"], cpf["abstain"]), ("cpf", "review", True))
        self.assertTrue(cpf["should_anonymize"])
        self.assertEqual(total["column_name"], "total_linhas")
        self.assertFalse(total["should_anonymize"])

    def test_batch_rejects_mismatched_prediction_count(self):
        prediction = {"answers": {"should_anonymize": {"noul": 0.8}}}
        for batch in ([], [prediction, prediction]):
            with self.subTest(batch=batch):
                self.agent.predict_batch.return_value = batch
                with self.assertRaisesRegex(ValueError, "number of predictions"):
                    self.decider.predict_dataset({"columns": [{"name": "cpf"}]})

    def test_invalid_scores_are_rejected_in_both_prediction_paths(self):
        for answer in ({}, {"noul": float("nan")}, {"noul": float("inf")}, {"noul": -0.1}, {"noul": 1.1}):
            with self.subTest(answer=answer):
                prediction = {"answers": {"should_anonymize": answer}}
                self.agent.predict.return_value = prediction
                self.agent.predict_batch.return_value = [prediction]
                with self.assertRaises((KeyError, ValueError)):
                    self.decider.predict_column({}, {"name": "cpf"})
                with self.assertRaises((KeyError, ValueError)):
                    self.decider.predict_dataset({"columns": [{"name": "cpf"}]})
