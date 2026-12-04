"""Time the workspace-scoped top-five pgvector query over synthetic chunks."""

import argparse
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import random
import re
import secrets
import statistics
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
DIMENSIONS = 1536
CHUNKS = 10000
MEASURED_QUERIES = 30


def synthetic_vector(rng):
    """Create a normalized sparse vector; it is not a real text embedding."""
    vector = [0.0] * DIMENSIONS
    for position in rng.sample(range(DIMENSIONS), 32):
        vector[position] = rng.uniform(-1, 1)
    length = math.sqrt(sum(value * value for value in vector))
    return [value / length for value in vector]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"(?:[0-9a-fA-F]{7,40}|unknown)", args.commit):
        parser.error("--commit must be a Git hash or 'unknown'")

    import os
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    import django
    django.setup()
    from django.db import connection
    from pgvector.django import CosineDistance
    from ask.services import searchable_chunks
    from documents.models import Chunk, Document
    from users.models import User, Workspace

    slug = "benchmark-search-" + secrets.token_hex(10)
    workspace = Workspace.objects.create(name="Temporary retrieval benchmark", slug=slug)
    try:
        user = User.objects.create_user(email=f"{slug}@example.invalid", password=None, workspace=workspace)
        document = Document.objects.create(workspace=workspace, title="Synthetic retrieval benchmark", file_path="",
                                           file_type=Document.FileType.PDF, size=0, status=Document.Status.READY,
                                           uploaded_by=user)
        # Reproducibility matters for synthetic vectors; these are not security values.
        rng = random.Random(495)  # nosec B311
        first_vector = None
        started = perf_counter()
        for offset in range(0, CHUNKS, 200):
            batch = []
            for position in range(offset, min(offset + 200, CHUNKS)):
                vector = synthetic_vector(rng)
                if first_vector is None:
                    first_vector = vector
                batch.append(Chunk(workspace=workspace, document=document, text=f"Synthetic chunk {position}",
                                   page=position // 100 + 1, order=position, embedding=vector))
            Chunk.objects.bulk_create(batch, batch_size=200)
            if (offset + len(batch)) % 2000 == 0:
                print(f"Prepared {offset + len(batch)}/{CHUNKS} synthetic chunks", flush=True)
        setup_seconds = round(perf_counter() - started, 3)
        # Refresh planner statistics; no table data outside this workspace is changed.
        with connection.cursor() as cursor:
            cursor.execute("ANALYZE documents_chunk")

        def query():
            return (searchable_chunks(user).select_related("document")
                    .annotate(distance=CosineDistance("embedding", first_vector))
                    .order_by("distance")[:5])

        plan = query().explain()
        for _ in range(5):
            list(query())
        samples = []
        for _ in range(MEASURED_QUERIES):
            start = perf_counter()
            rows = list(query())
            elapsed_ms = round((perf_counter() - start) * 1000, 2)
            valid = len(rows) == 5 and all(row.workspace_id == workspace.pk for row in rows)
            samples.append({"duration_ms": elapsed_ms, "success": valid, "result_count": len(rows)})
        durations = sorted(row["duration_ms"] for row in samples if row["success"])
        report = {
            "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "commit": args.commit, "scope": "workspace-scoped Django ORM top-five pgvector query; excludes embedding API and answer generation",
            "dataset": {"chunks": CHUNKS, "documents": 1, "dimensions": DIMENSIONS,
                        "vector_description": "deterministic normalized synthetic vectors with 32 nonzero dimensions; not real embeddings"},
            "warmup_queries": 5, "measured_queries": MEASURED_QUERIES,
            "setup_seconds": setup_seconds,
            "database_plan": plan,
            "hnsw_index_used": "chunk_embedding_index" in plan,
            "summary": {"successes": len(durations), "failures": len(samples) - len(durations),
                        "median_ms": round(statistics.median(durations), 2) if durations else None,
                        "p95_ms": durations[math.ceil(0.95 * len(durations)) - 1] if len(durations) >= 20 else None,
                        "max_ms": max(durations) if durations else None},
            "samples": samples,
        }
        output = Path("evals/performance-results")
        output.mkdir(parents=True, exist_ok=True)
        name = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S") + "-retrieval-" + args.commit + ".json"
        path = output / name
        with path.open("x", encoding="utf-8") as output_file:
            output_file.write(json.dumps(report, indent=2) + "\n")
        print(f"Retrieval results: {report['summary']}; HNSW index used: {report['hnsw_index_used']}", flush=True)
        print(f"Report saved: {path}", flush=True)
    finally:
        Workspace.objects.filter(pk=workspace.pk, slug=slug).delete()
        # Restore planner statistics after removing the synthetic rows.
        with connection.cursor() as cursor:
            cursor.execute("ANALYZE documents_chunk")
        print("Temporary retrieval workspace removed.", flush=True)


if __name__ == "__main__":
    main()
