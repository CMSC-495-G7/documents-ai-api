"""Create a concise Markdown report from a benchmark_workloads JSON file."""

import argparse
import json
import math
from pathlib import Path
import statistics


def summarize_group(cases):
    samples = [sample for case in cases for sample in case["samples"]]
    successful = [sample for sample in samples if sample["success"]]
    times = sorted(sample["duration_ms"] for sample in successful)
    deltas = [sample["first_delta_ms"] for sample in successful if sample["first_delta_ms"] is not None]
    rates = [case["summary"]["attempts_per_second"] for case in cases]
    return {
        "attempts": len(samples),
        "successes": len(successful),
        "failures": len(samples) - len(successful),
        "median_ms": statistics.median(times) if times else None,
        "p95_ms": times[math.ceil(0.95 * len(times)) - 1] if len(times) >= 20 else None,
        "max_ms": max(times) if times else None,
        "first_delta_ms": statistics.median(deltas) if deltas else None,
        "mean_attempts_per_second": statistics.mean(rates) if rates else None,
    }


def show(value):
    return "—" if value is None else f"{value:.2f}"


def make_report(data, input_name, ingestion=None, retrieval=None, environment=None):
    lines = [
        "# Local API performance study", "",
        f"- Date: {data['timestamp_utc']} (UTC)",
        f"- Application commit: `{data['commit']}`; the harness runs from the working tree.",
        f"- Answer provider and model: {data['answer_provider']} / `{data['answer_model']}`",
        f"- Embedding model: `{data['embedding_model']}`; similarity cutoff: {data['similarity_cutoff']}",
        f"- Client: {data['runtime']['client']}; Python {data['runtime']['python']}",
        f"- Server: {data['runtime']['server']}; corpus: {data['runtime']['corpus']}",
        f"- Raw measurements: `{input_name}`",
        *([f"- Environment: {environment}"] if environment else []), "",
        "## Authenticated document-list requests", "",
        "Three runs of 30 requests at each worker count. Latencies are pooled across successful requests; "
        "p95 uses the nearest-rank method. Throughput is the mean of the three per-run attempt rates.", "",
        "| Workers | Success / attempts | Failures | Median (ms) | p95 (ms) | Mean attempts/s |",
        "| ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    document_rows = []
    document_cases = []
    for workers in sorted({c["workers"] for c in data["cases"] if c["workload"] == "document_list"}):
        cases = [c for c in data["cases"] if c["workload"] == "document_list" and c["workers"] == workers]
        s = summarize_group(cases)
        document_rows.append((workers, s))
        document_cases.append((workers, cases))
        lines.append(f"| {workers} | {s['successes']}/{s['attempts']} | {s['failures']} | "
                     f"{show(s['median_ms'])} | {show(s['p95_ms'])} | {show(s['mean_attempts_per_second'])} |")
    if len(document_rows) >= 2:
        first_workers, first = document_rows[0]
        last_workers, last = document_rows[-1]
        first_label = "worker" if first_workers == 1 else "workers"
        last_label = "worker" if last_workers == 1 else "workers"
        lines.extend(["", f"In this short test, the mean attempt rate changed from "
                      f"{show(first['mean_attempts_per_second'])}/s at {first_workers} {first_label} to "
                      f"{show(last['mean_attempts_per_second'])}/s at {last_workers} {last_label}, "
                      f"while successful-request p95 changed from {show(first['p95_ms'])} ms to "
                      f"{show(last['p95_ms'])} ms. Compare those changes with the failure counts; "
                      "they are observations for this environment, not a capacity guarantee."])
    if any(len(cases) > 1 for _, cases in document_cases):
        lines.extend(["", "Per-run ranges show variability that the pooled table can hide:", "",
                      "| Workers | Attempts/s range | p95 range (ms) |",
                      "| ---: | ---: | ---: |"])
        for workers, cases in document_cases:
            rates = [case["summary"]["attempts_per_second"] for case in cases
                     if case["summary"]["attempts_per_second"] is not None]
            p95s = [case["summary"]["p95_success_ms"] for case in cases
                    if case["summary"]["p95_success_ms"] is not None]
            rate_range = f"{show(min(rates))}–{show(max(rates))}" if rates else "—"
            p95_range = f"{show(min(p95s))}–{show(max(p95s))}" if p95s else "—"
            lines.append(f"| {workers} | {rate_range} | {p95_range} |")
    ai_cases = [c for c in data["cases"] if c["workload"] == "ask_stream"]
    if ai_cases:
        lines.extend([
            "", "## Real-provider streamed answers", "",
            "Each run has two requests per worker; rows combine the runs at each worker count. "
            "A success requires HTTP 200, "
            "a text delta, a completed event, the expected model, nonempty answer text, and a citation to the synthetic document. "
            "First-delta time runs from request start to the first streamed text; total time ends after the stream closes.", "",
            "| Workers | Runs | Success / attempts | Failures | Median first delta (ms) | Median complete (ms) | Maximum complete (ms) |",
            "| ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        ])
        for workers in sorted({c["workers"] for c in ai_cases}):
            cases = [c for c in ai_cases if c["workers"] == workers]
            s = summarize_group(cases)
            lines.append(f"| {workers} | {len(cases)} | {s['successes']}/{s['attempts']} | {s['failures']} | "
                         f"{show(s['first_delta_ms'])} | {show(s['median_ms'])} | {show(s['max_ms'])} |")
        lines.extend(["", "AI sample sizes are too small for a meaningful p95 or scalability conclusion. "
                      "The checks did not grade whether the answer was factually correct."])
    if ingestion is not None:
        lines.extend([
            "", "## Synthetic PDF ingestion", "",
            f"Three sequential uploads of a {ingestion['pdf_pages']}-page, {ingestion['pdf_bytes']:,}-byte "
            f"synthetic PDF, with status polled every {ingestion['poll_interval_seconds']} seconds. "
            f"Embedding model: `{ingestion['embedding_model']}`. "
            f"Raw measurements: `{ingestion.get('_source', 'see ingestion JSON')}`.", "",
            "| Run | Status | Upload response (s) | Upload to observed status (s) |",
            "| ---: | --- | ---: | ---: |",
        ])
        for row in ingestion["results"]:
            lines.append(f"| {row['trial']} | {row['status']} | {show(row.get('upload_seconds'))} | "
                         f"{show(row.get('ready_or_failure_seconds', row.get('elapsed_seconds')))} |")
        ready = [row["ready_or_failure_seconds"] for row in ingestion["results"] if row["status"] == "ready"]
        if ready:
            lines.extend(["", f"{len(ready)}/{len(ingestion['results'])} uploads reached Ready; "
                          f"observed Ready times ranged from {min(ready):.2f} to {max(ready):.2f} seconds. "
                          "The project target is five minutes per 20-page upload."])
        lines.extend(["", "These short, repetitive synthetic pages do not represent every 20-page document. "
                      "Polling introduces observation delay; failed or timed-out runs must not be counted as Ready."])
    if retrieval is not None:
        s = retrieval["summary"]
        d = retrieval["dataset"]
        lines.extend([
            "", "## Top-five retrieval with synthetic chunks", "",
            f"{d['chunks']:,} chunks; {retrieval['warmup_queries']} warm-up and "
            f"{retrieval['measured_queries']} measured sequential queries. "
            "Timings include the workspace-scoped database query and returned rows; "
            f"they exclude question embedding and answer generation. Raw measurements: "
            f"`{retrieval.get('_source', 'see retrieval JSON')}`.", "",
            "| Success / attempts | Failures | Median (ms) | p95 (ms) | Maximum (ms) | HNSW index in plan |",
            "| ---: | ---: | ---: | ---: | ---: | --- |",
            f"| {s['successes']}/{retrieval['measured_queries']} | {s['failures']} | "
            f"{show(s['median_ms'])} | {show(s['p95_ms'])} | {show(s['max_ms'])} | "
            f"{'Yes' if retrieval['hnsw_index_used'] else 'No'} |", "",
            f"Dataset: {d['vector_description']}. The chosen query plan is recorded in the retrieval JSON; "
            "do not attribute these timings to an index unless the recorded plan used it.",
        ])
        if s["p95_ms"] is not None:
            lines.extend(["", f"The observed p95 database-query time was {s['p95_ms']:.2f} ms; "
                          "the project target for top-five search is one second. This comparison excludes "
                          "embedding and answer generation and applies only to this synthetic dataset."])
    lines.extend([
        "", "## Interpretation and limits", "",
        "The document-list scenarios show observed behavior at different levels of concurrent requests "
        "for this small local test. Compare throughput with latency and errors; a faster rate alone is not "
        "proof of capacity or sustained availability.", "",
        "The client ran in the same container as Django's development server, against one synthetic "
        "document; it does not represent real network latency, a production deployment, a large corpus, "
        "or a long-duration reliability test. The AI scenario used one synthetic chunk and a live "
        "external provider; provider latency and cost vary. The teammate's separate answer-quality "
        "evaluation remains necessary.", "",
    ])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--ingestion", type=Path, help="Optional ingestion JSON report")
    parser.add_argument("--retrieval", type=Path, help="Optional retrieval JSON report")
    parser.add_argument("--environment", help="Optional hardware and software context")
    parser.add_argument("--overwrite", action="store_true")
    args = parser.parse_args()
    destination = args.report.with_suffix(".md")
    if destination.exists() and not args.overwrite:
        raise SystemExit(f"{destination} already exists; use --overwrite to replace it.")
    data = json.loads(args.report.read_text(encoding="utf-8"))
    ingestion = json.loads(args.ingestion.read_text(encoding="utf-8")) if args.ingestion else None
    retrieval = json.loads(args.retrieval.read_text(encoding="utf-8")) if args.retrieval else None
    for supplement in (ingestion, retrieval):
        if supplement is not None and supplement["commit"] != data["commit"]:
            raise SystemExit("Reports use different application commits; summarize them separately.")
    if ingestion is not None:
        ingestion["_source"] = args.ingestion.name
    if retrieval is not None:
        retrieval["_source"] = args.retrieval.name
    destination.write_text(make_report(data, args.report.name, ingestion, retrieval, args.environment), encoding="utf-8")
    print(f"Report saved: {destination}")


if __name__ == "__main__":
    main()
