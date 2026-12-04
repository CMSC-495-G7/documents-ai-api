import io
import unittest
from unittest.mock import patch

from evals import benchmark_workloads as benchmark


class Response(io.BytesIO):
    status = 200


class BenchmarkWorkloadsTests(unittest.TestCase):
    def test_summary_keeps_failures_out_of_latency_and_in_success_rate(self):
        samples = [{"success": True, "duration_ms": n} for n in range(1, 21)]
        samples.append({"success": False, "duration_ms": 1000})
        result = benchmark.summarize(samples, 2.0)

        self.assertEqual((result["successes"], result["failures"]), (20, 1))
        self.assertEqual(result["p95_success_ms"], 19)
        self.assertEqual(result["max_success_ms"], 20)
        self.assertEqual(result["attempts_per_second"], 10.5)
        self.assertAlmostEqual(result["success_percent"], 95.24)

    def test_small_sample_does_not_claim_a_meaningful_p95(self):
        result = benchmark.summarize([{"success": True, "duration_ms": 3}], 1)
        self.assertIsNone(result["p95_success_ms"])

    @patch("evals.benchmark_workloads.local_request")
    def test_stream_requires_complete_answer_and_expected_citation(self, local_request):
        body = (b'event: delta\ndata: {"text":"Two"}\n\n'
                b'event: done\ndata: {"answer":"Two days [1]", "model":"test-model",'
                b' "citations":[{"document_title":"Synthetic benchmark policy"}]}\n\n')
        local_request.return_value = Response(body)

        result = benchmark.request_once("test-token", "ask_stream", "test-model")

        self.assertTrue(result["success"])
        self.assertIsNotNone(result["first_delta_ms"])
        self.assertEqual(result["http_status"], 200)

    @patch("evals.benchmark_workloads.local_request")
    def test_stream_error_counts_as_failure_even_with_http_200(self, local_request):
        local_request.return_value = Response(b'event: error\ndata: {"detail":"unavailable"}\n\n')

        result = benchmark.request_once("test-token", "ask_stream", "test-model")

        self.assertFalse(result["success"])
        self.assertEqual(result["http_status"], 200)
        self.assertEqual(result["error"], "stream_error")

    @patch("evals.benchmark_workloads.local_request")
    def test_done_without_streamed_text_is_not_counted_as_success(self, local_request):
        local_request.return_value = Response(
            b'event: done\ndata: {"answer":"Two days [1]", "model":"test-model",'
            b' "citations":[{"document_title":"Synthetic benchmark policy"}]}\n\n'
        )

        result = benchmark.request_once("test-token", "ask_stream", "test-model")

        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "missing_delta_answer_model_or_citation")

    @patch("evals.benchmark_workloads.local_request", side_effect=ConnectionResetError())
    def test_connection_failure_is_recorded(self, local_request):
        result = benchmark.request_once("test-token", "document_list", "test-model")
        self.assertFalse(result["success"])
        self.assertEqual(result["error"], "ConnectionResetError")


if __name__ == "__main__":
    unittest.main()
