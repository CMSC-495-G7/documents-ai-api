"""HTTP requests restricted to the local API used by the benchmarks."""

from contextlib import contextmanager
from http.client import HTTPConnection
from urllib.error import HTTPError

_PATHS = {"/api/documents", "/api/ask/stream"}


@contextmanager
def local_request(path, *, headers, timeout, data=None, method="GET"):
    if path not in _PATHS:
        raise ValueError("Unexpected benchmark endpoint")

    connection = HTTPConnection("127.0.0.1", 8000, timeout=timeout)
    try:
        connection.request(method, path, body=data, headers=headers)
        response = connection.getresponse()
        if response.status >= 300:
            raise HTTPError(path, response.status, response.reason, response.headers, None)
        yield response
    finally:
        connection.close()
