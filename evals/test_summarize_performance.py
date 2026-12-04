import unittest

from evals.summarize_performance import make_report, summarize_group


class PerformanceSummaryTests(unittest.TestCase):
    def test_group_uses_only_successful_samples_for_latency(self):
        cases = [{"samples": [
            {"success": True, "duration_ms": 100, "first_delta_ms": None},
            {"success": True, "duration_ms": 300, "first_delta_ms": None},
            {"success": False, "duration_ms": 900, "first_delta_ms": None},
        ], "summary": {"attempts_per_second": 3.0}}]

        result = summarize_group(cases)

        self.assertEqual((result["successes"], result["failures"]), (2, 1))
        self.assertEqual(result["median_ms"], 200)
        self.assertEqual(result["max_ms"], 300)
        self.assertIsNone(result["p95_ms"])

    def test_report_labels_small_ai_sample_and_limits(self):
        data = {
            "timestamp_utc": "2026-12-04T00:00:00+00:00", "commit": "1234567",
            "answer_provider": "openai", "answer_model": "example-model",
            "embedding_model": "example-embedding", "similarity_cutoff": 0.4,
            "runtime": {"client": "local", "python": "3.14", "server": "development", "corpus": "synthetic"},
            "cases": [{"workload": "ask_stream", "workers": 1,
                       "samples": [{"success": True, "duration_ms": 500, "first_delta_ms": 200}],
                       "summary": {"attempts_per_second": 2.0}}],
        }

        report = make_report(data, "results.json")

        self.assertIn("| 1 | 1 | 1/1 | 0 | 200.00 | 500.00 | 500.00 |", report)
        self.assertIn("too small for a meaningful p95", report)
        self.assertIn("did not grade whether the answer was factually correct", report)

    def test_report_includes_ingestion_and_retrieval_without_claiming_index_usage(self):
        data = {
            "timestamp_utc": "2026-12-04T00:00:00+00:00", "commit": "1234567",
            "answer_provider": "openai", "answer_model": "example-model",
            "embedding_model": "example-embedding", "similarity_cutoff": 0.4,
            "runtime": {"client": "local", "python": "3.14", "server": "development", "corpus": "synthetic"},
            "cases": [],
        }
        ingestion = {"pdf_pages": 20, "pdf_bytes": 1000, "poll_interval_seconds": 0.25,
                     "embedding_model": "example-embedding", "results": [
                         {"trial": 1, "status": "ready", "upload_seconds": 0.1, "ready_or_failure_seconds": 1.2},
                         {"trial": 2, "status": "failed", "upload_seconds": 0.1, "ready_or_failure_seconds": 2.2},
                     ]}
        retrieval = {"summary": {"successes": 30, "failures": 0, "median_ms": 20, "p95_ms": 40, "max_ms": 50},
                     "dataset": {"chunks": 10000, "vector_description": "synthetic"},
                     "warmup_queries": 5, "measured_queries": 30, "hnsw_index_used": False}

        report = make_report(data, "results.json", ingestion, retrieval)

        self.assertIn("1/2 uploads reached Ready", report)
        self.assertIn("| 30/30 | 0 | 20.00 | 40.00 | 50.00 | No |", report)
        self.assertIn("exclude question embedding and answer generation", report)


if __name__ == "__main__":
    unittest.main()
