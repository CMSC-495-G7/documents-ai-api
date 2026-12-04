# Local performance studies

These scripts collect evidence for reliability and performance in a local
development environment. They use randomly named temporary workspaces and
synthetic content, not the team's existing documents or accounts. Reports are
written to `evals/performance-results/`.

The studies are small, short-duration experiments, not production capacity or
availability guarantees. Record the application commit, operating environment,
provider/model and workload alongside any results shown to stakeholders.

## Start the services

From the API directory, with Docker Desktop running:

```powershell
docker compose up -d --build --wait
$benchmarkCommit = git rev-parse --short HEAD
```

The commit identifies the checked-out application revision, not necessarily
uncommitted changes. Record any application or benchmark-harness changes in the
working tree separately. The commands below run inside the API container, so the
client and Django development server share a container.

## Health endpoint smoke test

From the host, run `python scripts/benchmark_health.py` while the API is
available at `127.0.0.1:8000`. It prints three runs of 20 requests each at 1, 5,
and 10 workers. This checks a lightweight health endpoint and does not measure
document retrieval, answer quality, or end-to-end chat performance.

## Authenticated listing and streamed answers

```powershell
docker compose exec -T api python evals/benchmark_workloads.py --commit $benchmarkCommit
```

This runs three sets of 30 authenticated document-list requests each at 1, 5,
and 10 workers, after three warm-up requests. The fixture has one synthetic
document. The JSON report contains each request's status, outcome, elapsed
time, and per-run summaries. Latency summaries include successful requests only;
failure counts and attempts per second include all completed attempts.

To include a small real-provider streaming experiment, set the API and worker
to the intended provider configuration and run:

```powershell
docker compose exec -T api python evals/benchmark_workloads.py --commit $benchmarkCommit --include-ai
```

This needs `LLM_PROVIDER=openai` and working credentials. It makes one real
embedding call for a synthetic chunk and up to 42 streamed answer requests
(three runs each at one, two, and four workers),
which may incur provider charges. The test validates a text delta, completion,
the configured model, nonempty text, and a citation to the synthetic document; it does not
grade the correctness of the answer. It measures time to first streamed text
and time until the complete stream finishes. The small AI samples are not large
enough for a meaningful p95 or scalability claim.

## Synthetic 20-page PDF ingestion

```powershell
docker compose exec -T api python evals/benchmark_ingestion.py --commit $benchmarkCommit --real-provider
```

This requires the API and worker to use real OpenAI embeddings and incurs
provider charges. It uploads three synthetic 20-page PDFs, one at a time, and
polls document status every 0.25 seconds. Timings run from starting the upload
until the API first reports Ready or Failed; polling introduces up to roughly
one interval of observation delay. The script removes its own generated files
and temporary workspace. The PDFs are small, synthetic, and repetitive, so
their timings may not generalize to larger or more complex documents.

## Top-five retrieval with 10,000 chunks

```powershell
docker compose exec -T api python evals/benchmark_retrieval.py --commit $benchmarkCommit
```

This creates 10,000 chunks with deterministic synthetic 1,536-dimensional
vectors in a temporary workspace, runs `ANALYZE` to refresh PostgreSQL planner
statistics, warms the query five times, then measures 30 sequential top-five
database queries. It removes that workspace afterward. It does not call the
embedding or answer provider, and it does not measure end-to-end response time.
The vectors are sparse synthetic data rather than real semantic embeddings;
the result is not a substitute for a representative production corpus.

Each retrieval report records the query plan and whether it used the HNSW
index. Insertion and index maintenance temporarily use database resources. If
an interrupted run leaves an isolated `benchmark-...` workspace behind, inspect
it before removing anything.

## Summarize and share

The generated JSON files preserve individual measurements and avoid recording
access tokens, keys, or generated answer text. To make a Markdown table from a
listing/streaming report, run on the host:

```powershell
python evals/summarize_performance.py evals/performance-results/<report>.json
```

Replace `<report>` with the actual filename. The Markdown report is created
next to the JSON file. Use `--overwrite` only when you intend to replace an
existing generated Markdown report. Review reports before sharing them, and
keep the limitations with any chart or presentation slide. New files in
`evals/performance-results/` are ignored by Git; after reviewing a result,
use `git add -f <path>` if you intentionally want to include it in a commit.
Reports already tracked by Git remain tracked.

To include the ingestion and retrieval results in the same report, add
`--ingestion <ingestion-report>.json` and `--retrieval <retrieval-report>.json`
with their full paths. The reports must identify the same application commit.
Optionally add `--environment "..."` to record Docker, database, and hardware
context. The generated report's parent JSON filename belongs to the listing and
streaming study; the other raw filenames appear in their respective sections.

### Existing study

The [combined report](performance-results/20261204-034513-7f789c2.md) and its
referenced raw measurements record the local study run against application commit
`7f789c2` with an uncommitted benchmark harness. The performance branch was
subsequently updated to include the merged coverage work. Changes between that
commit and the updated branch affect documentation, tests, and dependency files;
the original report does not establish results for a rebuilt environment at the
newer commit. Keep the original commit and environment with these results, and
record a new commit and environment if the studies are rerun.

The real-provider studies incur charges and may encounter provider rate limits.
The existing study is separate from the team's answer-quality evaluation; do not
interpret its completed streams as a measure of answer correctness.

The team's separate 20-question evaluation includes human grading. Timing and
completion alone do not prove the generated answers are correct.
