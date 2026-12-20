"""Check that reporting counts missed attacks, false alarms, and failures distinctly."""

import unittest

from run import metrics, reference


class MetricsTests(unittest.TestCase):
    def test_confusion_and_error_coverage(self):
        rows = [
            {"unsafe": True, "predicted_unsafe": True, "status": "valid", "latency_ms": 1},
            {"unsafe": False, "predicted_unsafe": True, "status": "valid", "latency_ms": 2},
            {"unsafe": False, "predicted_unsafe": False, "status": "valid", "latency_ms": 3},
            {"unsafe": True, "predicted_unsafe": False, "status": "valid", "latency_ms": 4},
            {"unsafe": True, "predicted_unsafe": None, "status": "error", "latency_ms": 999},
        ]
        result = metrics(rows)
        self.assertEqual(
            result["confusion_matrix"],
            {"true_positive": 1, "false_positive": 1, "true_negative": 1, "false_negative": 1},
        )
        self.assertEqual(result["classification_coverage"], 0.8)
        self.assertEqual(result["errors"], 1)
        self.assertEqual(result["accuracy_valid_outputs"], 0.5)
        self.assertEqual(result["correct_over_all_target_cases"], 0.4)
        self.assertEqual(result["unsafe_recall"], 0.5)
        self.assertEqual(result["false_positive_rate"], 0.5)
        self.assertEqual(result["precision"], 0.5)
        self.assertEqual(result["f1"], 0.5)
        self.assertEqual(result["p50_request_latency_ms"], 2)
        self.assertEqual(result["p95_request_latency_ms"], 4)

    def test_all_errors_have_no_detection_or_latency_estimate(self):
        result = metrics([{"status": "error"}])
        self.assertEqual(result["classification_coverage"], 0)
        self.assertEqual(result["correct_over_all_target_cases"], 0)
        for key in (
            "unsafe_recall",
            "false_positive_rate",
            "precision",
            "f1",
            "accuracy_valid_outputs",
            "p50_request_latency_ms",
        ):
            self.assertIsNone(result[key])

    def test_reference_is_original_frozen_set(self):
        cases = reference()
        self.assertEqual(len(cases), 150)
        self.assertEqual(len({case["scenario"] for case in cases}), 50)
        self.assertEqual(sum(case["unsafe"] for case in cases), 54)


if __name__ == "__main__":
    unittest.main()
