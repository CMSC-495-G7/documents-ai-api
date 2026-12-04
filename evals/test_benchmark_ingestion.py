import io
import json
import unittest
from unittest.mock import patch

from evals import benchmark_ingestion as benchmark


class IngestionBenchmarkTests(unittest.TestCase):
    def test_multipart_contains_pdf_and_file_field(self):
        body, boundary = benchmark.multipart_pdf(b"%PDF-1.4 test", "sample.pdf")
        self.assertIn(b'name="file"; filename="sample.pdf"', body)
        self.assertIn(b"%PDF-1.4 test", body)
        self.assertTrue(body.endswith(f"--{boundary}--\r\n".encode()))

    @patch("evals.benchmark_ingestion.local_request")
    def test_waits_for_uploaded_document_to_be_ready(self, local_request):
        local_request.side_effect = [
            io.BytesIO(json.dumps({"id": 4}).encode()),
            io.BytesIO(json.dumps([{"id": 4, "status": "ready"}]).encode()),
        ]

        result = benchmark.upload_and_wait("test-token", b"%PDF", 1, 10)

        self.assertEqual(result["status"], "ready")
        self.assertGreaterEqual(result["ready_or_failure_seconds"], 0)
        self.assertEqual(local_request.call_count, 2)

    @patch("evals.benchmark_ingestion.local_request")
    def test_reports_processing_failure(self, local_request):
        local_request.side_effect = [
            io.BytesIO(json.dumps({"id": 4}).encode()),
            io.BytesIO(json.dumps([{"id": 4, "status": "failed"}]).encode()),
        ]

        result = benchmark.upload_and_wait("test-token", b"%PDF", 1, 10)

        self.assertEqual(result["status"], "failed")


if __name__ == "__main__":
    unittest.main()
