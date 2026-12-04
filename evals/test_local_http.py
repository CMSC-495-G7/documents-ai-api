import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from evals.local_http import local_request


class LocalHttpTests(unittest.TestCase):
    @patch("evals.local_http.HTTPConnection")
    def test_only_connects_to_loopback(self, connection_class):
        connection = connection_class.return_value
        connection.getresponse.return_value.status = 200

        with local_request("/api/documents", headers={"Authorization": "Bearer test"}, timeout=10):
            pass

        connection_class.assert_called_once_with("127.0.0.1", 8000, timeout=10)
        connection.request.assert_called_once_with(
            "GET", "/api/documents", body=None, headers={"Authorization": "Bearer test"}
        )
        connection.close.assert_called_once()

    @patch("evals.local_http.HTTPConnection")
    def test_rejects_unexpected_paths_without_connecting(self, connection_class):
        with self.assertRaises(ValueError):
            with local_request("file:///etc/passwd", headers={}, timeout=10):
                pass
        connection_class.assert_not_called()

    @patch("evals.local_http.HTTPConnection")
    def test_rejects_redirects_and_closes_connection(self, connection_class):
        connection = connection_class.return_value
        connection.getresponse.return_value.status = 302
        connection.getresponse.return_value.reason = "Found"

        with self.assertRaises(HTTPError) as error:
            with local_request("/api/documents", headers={}, timeout=10):
                pass

        self.assertEqual(error.exception.code, 302)
        error.exception.close()
        connection.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
