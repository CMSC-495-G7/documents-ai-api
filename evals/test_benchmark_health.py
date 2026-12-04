import unittest
from http.client import HTTPException
from unittest.mock import patch

from scripts import benchmark_health


class HealthBenchmarkTests(unittest.TestCase):
    @patch("scripts.benchmark_health.HTTPConnection")
    def test_request_uses_loopback_and_closes_connection(self, connection_class):
        connection = connection_class.return_value
        connection.getresponse.return_value.status = 200

        self.assertGreaterEqual(benchmark_health.measure_request(), 0)

        connection_class.assert_called_once_with("127.0.0.1", 8000, timeout=5)
        connection.request.assert_called_once_with("GET", "/api/health")
        connection.close.assert_called_once()

    @patch("scripts.benchmark_health.HTTPConnection")
    def test_redirect_is_counted_as_failure(self, connection_class):
        connection = connection_class.return_value
        connection.getresponse.return_value.status = 302

        with self.assertRaises(HTTPException):
            benchmark_health.measure_request()
        connection.close.assert_called_once()

    @patch("scripts.benchmark_health.measure_request", side_effect=PermissionError())
    def test_connection_errors_are_counted(self, measure_request):
        self.assertEqual(benchmark_health.measure_concurrent_requests(2, 1), ([], 2))


if __name__ == "__main__":
    unittest.main()
