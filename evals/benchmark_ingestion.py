"""Time three isolated synthetic 20-page PDF uploads through the real worker."""

import argparse
from datetime import datetime, timezone
from http.client import HTTPException
import json
from pathlib import Path
import re
import secrets
import statistics
import sys
from time import perf_counter, sleep
from urllib.error import HTTPError, URLError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evals.local_http import local_request


def multipart_pdf(pdf, filename):
    boundary = "benchmark-" + secrets.token_hex(12)
    header = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
              f'filename="{filename}"\r\nContent-Type: application/pdf\r\n\r\n').encode()
    return header + pdf + f"\r\n--{boundary}--\r\n".encode(), boundary


def upload_and_wait(token, pdf, trial, timeout):
    body, boundary = multipart_pdf(pdf, f"synthetic-performance-{trial}.pdf")
    headers = {"Authorization": f"Bearer {token}", "Content-Type": f"multipart/form-data; boundary={boundary}"}
    started = perf_counter()
    try:
        with local_request("/api/documents", headers=headers, data=body, method="POST", timeout=30) as response:
            uploaded = json.loads(response.read())
        upload_seconds = perf_counter() - started
        document_id = uploaded["id"]
        while perf_counter() - started < timeout:
            with local_request("/api/documents", headers={"Authorization": f"Bearer {token}"}, timeout=10) as response:
                documents = json.loads(response.read())
            document = next((item for item in documents if item["id"] == document_id), None)
            if not document:
                return {"trial": trial, "status": "missing", "upload_seconds": round(upload_seconds, 3)}
            if document["status"] in ("ready", "failed"):
                return {"trial": trial, "status": document["status"],
                        "upload_seconds": round(upload_seconds, 3),
                        "ready_or_failure_seconds": round(perf_counter() - started, 3)}
            sleep(0.25)
        return {"trial": trial, "status": "timeout", "upload_seconds": round(upload_seconds, 3),
                "ready_or_failure_seconds": round(perf_counter() - started, 3)}
    except HTTPError as exc:
        status_code = exc.code
        exc.close()
        return {"trial": trial, "status": "http_error", "http_status": status_code,
                "elapsed_seconds": round(perf_counter() - started, 3)}
    except (URLError, TimeoutError, ConnectionError, HTTPException, OSError, ValueError) as exc:
        return {"trial": trial, "status": type(exc).__name__,
                "elapsed_seconds": round(perf_counter() - started, 3)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--real-provider", action="store_true", help="Acknowledge real embedding API calls")
    args = parser.parse_args()
    if not re.fullmatch(r"(?:[0-9a-fA-F]{7,40}|unknown)", args.commit):
        parser.error("--commit must be a Git hash or 'unknown'")
    if not args.real_provider:
        parser.error("pass --real-provider to acknowledge embedding API calls")

    import os
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.conf import settings
    from django.core.files.storage import default_storage
    from documents.models import Document
    from documents.storage import delete_file
    from documents.tests.factories import pdf_with
    from users.models import User, Workspace
    from users.tokens import create_access_token

    if settings.LLM_PROVIDER != "openai":
        raise SystemExit("Real ingestion measurement requires LLM_PROVIDER=openai.")
    pages = ["\n".join([f"Synthetic policy page {number}."] +
                       ["Employees follow the published workplace procedures and contact their manager for guidance."] * 12)
             for number in range(1, 21)]
    pdf = pdf_with(*pages)
    slug = "benchmark-ingestion-" + secrets.token_hex(10)
    workspace = Workspace.objects.create(name="Temporary ingestion benchmark", slug=slug)
    try:
        user = User.objects.create_user(email=f"{slug}@example.invalid", password=None,
                                        workspace=workspace, role=User.Role.ADMIN)
        token = create_access_token(user)
        results = []
        for trial in range(1, 4):
            result = upload_and_wait(token, pdf, trial, timeout=320)
            results.append(result)
            print(f"Ingestion run {trial}: {result['status']} ({result.get('ready_or_failure_seconds', result.get('elapsed_seconds'))} s)", flush=True)
        report = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "commit": args.commit, "provider_mode": settings.LLM_PROVIDER,
            "embedding_model": settings.EMBEDDING_MODEL, "pdf_pages": 20,
            "pdf_bytes": len(pdf), "words_per_page": [len(page.split()) for page in pages],
            "poll_interval_seconds": 0.25, "timeout_seconds": 320,
            "scope": "synthetic PDF through upload API, Redis, Huey worker, extraction and real embeddings",
            "results": results,
        }
        output = Path("evals/performance-results")
        output.mkdir(parents=True, exist_ok=True)
        name = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-ingestion-" + args.commit + ".json"
        path = output / name
        with path.open("x", encoding="utf-8") as output_file:
            output_file.write(json.dumps(report, indent=2) + "\n")
        completed = [row["ready_or_failure_seconds"] for row in results if row["status"] == "ready"]
        if completed:
            print(f"Median upload-to-ready: {statistics.median(completed):.3f} seconds", flush=True)
        print(f"Report saved: {path}", flush=True)
    finally:
        # The random workspace is exclusive to this invocation. Remove only its
        # generated upload paths, and only delete its rows if file removal succeeds.
        paths = list(Document.objects.filter(workspace_id=workspace.pk).values_list("file_path", flat=True))
        for path in paths:
            if not re.fullmatch(r"documents/[0-9a-f]{32}\.pdf", path):
                raise RuntimeError("Unexpected benchmark upload path; workspace retained for inspection.")
        for path in paths:
            delete_file(path)
            if default_storage.exists(path):
                raise RuntimeError("Benchmark upload cleanup failed; workspace retained for inspection.")
        Workspace.objects.filter(pk=workspace.pk, slug=slug).delete()


if __name__ == "__main__":
    main()
