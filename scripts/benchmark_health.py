import statistics
from http.client import HTTPConnection, HTTPException
from time import perf_counter
from urllib.error import URLError
from concurrent.futures import ThreadPoolExecutor, as_completed

import math


def measure_request() -> float:
    start = perf_counter()

    connection = HTTPConnection("127.0.0.1", 8000, timeout=5)
    try:
        connection.request("GET", "/api/health")
        response = connection.getresponse()
        if response.status >= 300:
            raise HTTPException(f"Health endpoint returned HTTP {response.status}")
        response.read()
    finally:
        connection.close()

    end = perf_counter()
    return (end - start) * 1000  # ms


def measure_multiple_requests(count: int) -> tuple[list[float], int]:
    durations = []
    failures = 0

    for _ in range(count):
        try:
            durations.append(measure_request())
        except (URLError, TimeoutError, ConnectionError, HTTPException, OSError):
            failures += 1

    return durations, failures


def measure_concurrent_requests(count: int, workers: int) -> tuple[list[float], int]:
    durations = []
    failures = 0

    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = []

        for _ in range(count):
            futures.append(executor.submit(measure_request))

        for future in as_completed(futures):
            try:
                durations.append(future.result())
            except (URLError, TimeoutError, ConnectionError, HTTPException, OSError):
                failures += 1

    return durations, failures


def print_summary(durations: list[float | int], failures: int, elapsed_seconds: float | int):
    throughput = (len(durations) + failures) / elapsed_seconds
    print(f"Throughput: {throughput:.2f} attempts/second")

    for duration in durations:
        print(f"Duration: {duration:.2f} ms")

    print(f"Successful requests: {len(durations)}")
    print(f"Failed requests: {failures}")
    print(f"Total run time: {elapsed_seconds:.2f} seconds")
    success_rate = len(durations) / (len(durations) + failures) * 100
    print(f"Success rate: {success_rate:.2f} %")

    if durations:
        median = statistics.median(durations)
        print(f"Median duration: {median:.2f} ms")

        ordered = sorted(durations)
        rank = math.ceil(0.95 * len(ordered))
        p95 = ordered[rank - 1]
        print(f"95th percentile: {p95:.2f} ms")

    else:
        print("No successful requests; timing statistics are unavailable.")


if __name__ == "__main__":

    for workers in (1, 5, 10):
        for run in range(1, 4):
            print(f"\nWorkers: {workers}")
            print(f"\nRun: {run}")
            run_start = perf_counter()
            durations, failures = measure_concurrent_requests(20, workers)
            elapsed_seconds = perf_counter() - run_start
            print_summary(durations, failures, elapsed_seconds)
