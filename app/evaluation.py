"""Fixed-corpus evaluation using human-readable gold facts and passage references."""
import hashlib
import json
import logging
import platform
import sqlite3
from collections import defaultdict
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

from .ingest import job_status, perform_one, upload
from .query import Question, investigate
from .store import CONFIG_VERSION, MODES, Store, new_id, now, require, timestamp

ROOT = Path(__file__).resolve().parents[1] / "data"
LOG = logging.getLogger("tracegraph.evaluation")


def seed(store):
    root = ROOT / "synthetic"
    entries = json.loads((root / "manifest.json").read_text())
    for item in entries:
        values = {key: value for key, value in item.items() if key != "file"}
        yield upload(store, **values, filename=item["file"], mime="text/markdown", raw=(root / item["file"]).read_bytes())


def seed_complete(store):
    jobs = list(seed(store))
    while perform_one(store):
        pass
    if any(job_status(store, item["job_id"])["status"] != "complete" for item in jobs):
        raise RuntimeError("Synthetic corpus did not index completely.")
    return jobs


def passage_id(reference, sources):
    key = (reference["source"], timestamp(reference["effective_at"]))
    return sources[key][reference["ordinal"]]


def ratio(a, b):
    return a / b if b else None


def average(values):
    measured = [value for value in values if value is not None]
    return round(mean(measured), 5) if measured else None


def percentile(values, q):
    ranked = sorted(values)
    position = q * (len(ranked) - 1)
    lower = int(position)
    upper = min(lower + 1, len(ranked) - 1)
    return round(ranked[lower] + (position - lower) * (ranked[upper] - ranked[lower]), 3)


def score(case, result, gold_pairs, id_to_source, k):
    gold = {chunk for _, chunk in gold_pairs}
    trace = result["trace"]
    selected = [item["chunk_id"] for item in trace["selected"]]
    hits = gold.intersection(selected)
    relevant_sources = {id_to_source[chunk] for chunk in gold}
    retrieved_sources = {id_to_source[chunk] for chunk in hits}
    claims = {
        (tuple(claim["fact"]), citation["chunk_id"])
        for claim in result["claims"] for citation in claim["citations"]
    }
    expected_facts = {fact for fact, _ in gold_pairs}
    observed_facts = {fact for fact, _ in claims}
    metrics = {
        "recall_at_k": ratio(len(hits), len(gold)),
        "precision_at_k": ratio(len(hits), k) if gold else None,
        "reciprocal_rank": next((1 / rank for rank, chunk in enumerate(selected, 1) if chunk in gold), 0) if gold else None,
        "source_coverage": ratio(len(retrieved_sources), len(relevant_sources)),
        "citation_precision": ratio(len(claims & gold_pairs), len(claims)),
        "grounded_claim_fraction": ratio(
            len({fact for fact, chunk in claims & gold_pairs}), len(observed_facts)
        ),
        "answer_completeness": ratio(len(observed_facts & expected_facts), len(expected_facts)),
        "outcome_correct": int(case["outcome"] == result["outcome"]),
    }
    return {
        "id": case["id"], "category": case["category"], "question": case["question"],
        "expected_outcome": case["outcome"], "outcome": result["outcome"],
        "abstained": result["abstained"], "expected_abstention": not gold,
        "expected": case["expected"], "gold_chunks": sorted(gold),
        "hits": sorted(hits), "selected": trace["selected"], "claims": result["claims"],
        "metrics": metrics, "stage_latency_ms": trace["latency_ms"],
        "context_token_estimate": trace["context_token_estimate"], "cost_usd": trace["cost_usd"],
        "graph_chunks": [entry["chunk_id"] for entry in trace["routes"].get("graph", [])],
    }


def aggregate(rows):
    successful = [row for row in rows if "error" not in row]
    metrics = {
        name: average([row["metrics"][name] for row in successful])
        for name in (successful[0]["metrics"] if successful else ())
    }
    times = defaultdict(list)
    for row in successful:
        for stage, elapsed in row["stage_latency_ms"].items():
            times[stage].append(elapsed)
    true_abstentions = sum(row["abstained"] and row["expected_abstention"] for row in successful)
    return {
        **metrics, "case_count": len(rows), "error_rate": ratio(len(rows) - len(successful), len(rows)),
        "abstention_precision": ratio(true_abstentions, sum(row["abstained"] for row in successful)),
        "abstention_recall": ratio(true_abstentions, sum(row["expected_abstention"] for row in successful)),
        "mean_context_token_estimate": average([row["context_token_estimate"] for row in successful]),
        "external_cost_usd": round(sum(row["cost_usd"] for row in successful), 5),
        "provider_tokens": None,
        "latency_ms": {stage: {"p50": percentile(values, .5), "p95": percentile(values, .95)} for stage, values in times.items()},
    }


def evaluate(k=5):
    benchmark_path = ROOT / "benchmark-v1.json"
    contents = benchmark_path.read_bytes()
    benchmark = json.loads(contents)
    results = {}
    with TemporaryDirectory(prefix="tracegraph-eval-") as temp:
        store = Store(temp, "benchmark")
        store.migrate()
        jobs = seed_complete(store)
        with store.connection() as db:
            indexed = list(db.execute("""
                SELECT c.id, c.ordinal, d.source, v.effective_at, c.passage FROM chunks c
                JOIN versions v ON c.version_id=v.id JOIN documents d ON v.doc_id=d.id
            """))
            extracted = db.execute("SELECT count(*) FROM relations").fetchone()[0]
        id_to_source = {row["id"]: row["source"] for row in indexed}
        sources: defaultdict[tuple[str, str], dict[int, str]] = defaultdict(dict)
        for row in indexed:
            sources[row["source"], row["effective_at"]][row["ordinal"]] = row["id"]
        gold = {}
        for case in benchmark["cases"]:
            gold[case["id"]] = {
                (tuple(item["fact"]), passage_id(item["passage"], sources))
                for item in case["expected"]
            }
        for mode in MODES:
            rows = []
            for case in benchmark["cases"]:
                try:
                    result = investigate(
                        store, "evaluator", Question(case["question"], mode, k=k, **case["filters"]), persist=False
                    )
                    rows.append(score(case, result, gold[case["id"]], id_to_source, k))
                except Exception as error:
                    LOG.error("event=benchmark_case_failure mode=%s case=%s type=%s", mode, case["id"], type(error).__name__)
                    rows.append({"id": case["id"], "category": case["category"], "error": type(error).__name__})
            categories = sorted({case["category"] for case in rows})
            results[mode] = {
                "aggregate": aggregate(rows), "cases": rows,
                "categories": {category: aggregate([row for row in rows if row["category"] == category]) for category in categories},
            }
    gained, lost = [], []
    for baseline, graph in zip(results["hybrid"]["cases"], results["graph"]["cases"], strict=True):
        if "error" in baseline or "error" in graph:
            continue
        graph_hits, hybrid_hits = set(graph["hits"]), set(baseline["hits"])
        if added := ((graph_hits - hybrid_hits) & set(graph["graph_chunks"])):
            gained.append({"case": graph["id"], "chunks": sorted(added)})
        if displaced := (hybrid_hits - graph_hits):
            lost.append({"case": graph["id"], "chunks": sorted(displaced)})
    # Corpus authors use one evidence statement per line in the first paragraph.
    expected_edges = sum(
        sum(line.startswith(("Deployment ", "Incident ", "Dependency ", "Runbook "))
            for line in row["passage"].splitlines())
        for row in indexed if row["ordinal"] == 0
    )
    return {
        "benchmark": benchmark["version"], "sha256": hashlib.sha256(contents).hexdigest(),
        "config": CONFIG_VERSION, "k": k, "case_count": len(benchmark["cases"]),
        "runtime": {"python": platform.python_version(), "sqlite": sqlite3.sqlite_version,
                    "platform": platform.system(), "machine": platform.machine()},
        "corpus": {"versions": len(jobs), "passages": len(indexed), "relations": extracted,
                   "expected_relation_lines": expected_edges, "relation_coverage": ratio(extracted, expected_edges),
                   "index_error_rate": 0},
        "graph_delta_vs_hybrid": {"added_needed_passages": gained, "displaced_needed_passages": lost},
        "modes": results,
    }


def save_evaluation(store, k):
    report = evaluate(k)
    run_id = new_id()
    with store.connection(write=True) as db:
        db.execute("INSERT INTO evaluations VALUES(?,?,?)", (run_id, now(), json.dumps(report)))
    return {"id": run_id, **report}


def evaluation_result(store, run_id):
    with store.connection() as db:
        report = require(db.execute("SELECT report FROM evaluations WHERE id=?", (run_id,)).fetchone())
        return {"id": run_id, **json.loads(report["report"])}
