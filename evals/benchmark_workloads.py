"""Measure isolated local API workloads; no user documents or credentials are used.

Run inside the API container; see performance.md for the procedure and limits.
"""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from http.client import HTTPException
import json
import math
from pathlib import Path
import platform
import re
import secrets
import statistics
import sys
from time import perf_counter
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

BASE = "http://127.0.0.1:8000"
TITLE = "Synthetic benchmark policy"
QUESTION = "How many days per week may employees work remotely?"
TEXT = QUESTION + " Employees may work remotely two days per week."


def nearest_rank(values, percentile):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[math.ceil(percentile * len(ordered)) - 1]


def summarize(samples, elapsed):
    successful = [item["duration_ms"] for item in samples if item["success"]]
    completed = len(samples)
    return {
        "attempts": completed,
        "successes": len(successful),
        "failures": completed - len(successful),
        "success_percent": round(100 * len(successful) / completed, 2) if completed else None,
        "wall_seconds": round(elapsed, 3),
        "attempts_per_second": round(completed / elapsed, 2) if elapsed > 0 else None,
        "successes_per_second": round(len(successful) / elapsed, 2) if elapsed > 0 else None,
        "median_success_ms": round(statistics.median(successful), 2) if successful else None,
        # With fewer than 20 successful observations a p95 is not informative.
        "p95_success_ms": round(nearest_rank(successful, 0.95), 2) if len(successful) >= 20 else None,
        "max_success_ms": round(max(successful), 2) if successful else None,
    }


def request_once(token, kind, expected_model):
    headers = {"Authorization": f"Bearer {token}"}
    if kind == "document_list":
        request = Request(BASE + "/api/documents", headers=headers)
    else:
        headers.update({"Accept": "text/event-stream", "Content-Type": "application/json"})
        request = Request(BASE + "/api/ask/stream", headers=headers,
                          data=json.dumps({"question": QUESTION}).encode("utf-8"), method="POST")

    started = perf_counter()
    first_delta_ms = None
    status = None
    error = None
    success = False
    try:
        with urlopen(request, timeout=75) as response:
            status = response.status
            if kind == "document_list":
                documents = json.loads(response.read())
                success = any(item.get("title") == TITLE for item in documents)
                if not success:
                    error = "expected_document_missing"
            else:
                event = ""
                done = None
                for raw_line in response:
                    line = raw_line.decode("utf-8").strip()
                    if line.startswith("event:"):
                        event = line[6:].strip()
                    elif line.startswith("data:"):
                        payload = json.loads(line[5:].strip())
                        if event == "delta" and first_delta_ms is None:
                            first_delta_ms = round((perf_counter() - started) * 1000, 2)
                        elif event == "done":
                            done = payload
                        elif event == "error":
                            error = "stream_error"
                if done:
                    success = (
                        first_delta_ms is not None
                        and done.get("model") == expected_model
                        and bool(done.get("answer", "").strip())
                        and any(c.get("document_title") == TITLE for c in done.get("citations", []))
                    )
                    if not success:
                        error = "missing_delta_answer_model_or_citation"
                elif not error:
                    error = "stream_ended_without_done"
    except HTTPError as exc:
        status = exc.code
        error = "http_error"
    except (URLError, TimeoutError, ConnectionError, HTTPException, OSError, ValueError) as exc:
        error = type(exc).__name__

    return {
        "success": bool(success),
        "http_status": status,
        "error": error,
        "duration_ms": round((perf_counter() - started) * 1000, 2),
        "first_delta_ms": first_delta_ms,
    }


def run_scenario(token, kind, workers, count, expected_model, repeat):
    started = perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [executor.submit(request_once, token, kind, expected_model) for _ in range(count)]
        samples = [future.result() for future in as_completed(futures)]
    elapsed = perf_counter() - started
    return {"workload": kind, "workers": workers, "repeat": repeat,
            "summary": summarize(samples, elapsed), "samples": samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True, help="Application commit identifier")
    parser.add_argument("--include-ai", action="store_true", help="Make paid real-provider requests")
    args = parser.parse_args()
    if not re.fullmatch(r"(?:[0-9a-fA-F]{7,40}|unknown)", args.commit):
        parser.error("--commit must be a Git hash or 'unknown'")

    import os
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.conf import settings
    from core import llm
    from documents.models import Chunk, Document
    from users.models import User, Workspace
    from users.tokens import create_access_token

    if args.include_ai and settings.LLM_PROVIDER != "openai":
        raise SystemExit("Real AI measurement requires LLM_PROVIDER=openai; no report was created.")
    # One synthetic embedding is needed to exercise the actual retrieval path.
    embedding = llm.embed([TEXT])[0] if args.include_ai else None
    slug = "benchmark-" + secrets.token_hex(12)
    workspace = Workspace.objects.create(name="Temporary benchmark", slug=slug)
    cases = []
    try:
        user = User.objects.create_user(email=f"{slug}@example.invalid", password=None, workspace=workspace)
        document = Document.objects.create(workspace=workspace, title=TITLE, file_path="",
                                           file_type=Document.FileType.PDF, size=0,
                                           status=Document.Status.READY, uploaded_by=user)
        if embedding is not None:
            Chunk.objects.create(workspace=workspace, document=document, text=TEXT,
                                 page=1, order=0, embedding=embedding)
        token = create_access_token(user)
        for _ in range(3):
            if not request_once(token, "document_list", settings.CHAT_MODEL)["success"]:
                raise RuntimeError("Document-list warm-up failed; measured runs were not started.")
        for workers in (1, 5, 10):
            for repeat in range(1, 4):
                result = run_scenario(token, "document_list", workers, 30, settings.CHAT_MODEL, repeat)
                cases.append(result)
                s = result["summary"]
                print(f"Document list workers={workers}, run={repeat}: {s['successes']}/{s['attempts']} successful", flush=True)
        if args.include_ai:
            for workers in (1, 2, 4):
                for repeat in range(1, 4):
                    result = run_scenario(token, "ask_stream", workers, workers * 2, settings.CHAT_MODEL, repeat)
                    cases.append(result)
                    s = result["summary"]
                    print(f"AI stream workers={workers}, run={repeat}: {s['successes']}/{s['attempts']} successful", flush=True)
        report = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "commit": args.commit,
            "provider_mode": settings.LLM_PROVIDER,
            "answer_provider": workspace.answer_provider,
            "answer_model": settings.CHAT_MODEL,
            "embedding_model": settings.EMBEDDING_MODEL,
            "similarity_cutoff": settings.ASK_SIMILARITY_CUTOFF,
            "runtime": {"client": "Python inside API container", "python": platform.python_version(),
                        "server": "Django development server", "corpus": "one synthetic ready document and one chunk" if args.include_ai else "one synthetic ready document"},
            "cases": cases,
        }
        output = Path("evals/performance-results")
        output.mkdir(parents=True, exist_ok=True)
        filename = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-" + args.commit + ".json"
        path = output / filename
        with path.open("x", encoding="utf-8") as output_file:
            output_file.write(json.dumps(report, indent=2) + "\n")
        print(f"Report saved: {path}", flush=True)
    finally:
        # Restrict cleanup to the workspace created by this invocation.
        Workspace.objects.filter(pk=workspace.pk, slug=slug).delete()


if __name__ == "__main__":
    main()
