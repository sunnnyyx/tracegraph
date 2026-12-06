"""Independent retrieval stress fixture with an optional local MiniLM comparison."""
import argparse
import hashlib
import json
import time
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from typing import Any

from app.evaluation import percentile
from app.ingest import perform_one, upload
from app.query import Question, search
from app.store import MODES, Store

ROOT = Path(__file__).resolve().parents[1]
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"


class MiniLM:
    def __init__(self, location: Path) -> None:
        import numpy
        import onnxruntime
        from tokenizers import Tokenizer

        onnxruntime.disable_telemetry_events()
        self.np = numpy
        self.tokenizer = Tokenizer.from_file(str(location / "tokenizer.json"))
        self.tokenizer.enable_padding()
        self.tokenizer.enable_truncation(max_length=256)
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = onnxruntime.InferenceSession(
            str(location / "model.onnx"), sess_options=options, providers=["CPUExecutionProvider"]
        )
        self.inputs = {item.name for item in self.session.get_inputs()}

    def encode(self, texts: list[str]) -> Any:
        np = self.np
        batch = self.tokenizer.encode_batch(texts)
        features = {
            "input_ids": np.array([item.ids for item in batch], dtype=np.int64),
            "attention_mask": np.array([item.attention_mask for item in batch], dtype=np.int64),
            "token_type_ids": np.array([item.type_ids for item in batch], dtype=np.int64),
        }
        hidden, *_ = self.session.run(None, {key: value for key, value in features.items() if key in self.inputs})
        weights = features["attention_mask"][..., None].astype(np.float32)
        embeddings = (hidden * weights).sum(1) / weights.sum(1).clip(min=1)
        return embeddings / np.linalg.norm(embeddings, axis=1, keepdims=True).clip(min=1e-9)


def evaluate_holdout(path: Path, model: MiniLM | None) -> dict[str, Any]:
    raw = path.read_bytes()
    data = json.loads(raw)
    corpus = data["documents"]
    names = sorted(corpus)
    matrix = model.encode([corpus[name] for name in names]) if model else None
    results: dict[str, list[dict[str, Any]]] = {mode: [] for mode in MODES}
    if model:
        results["minilm"] = []
    with TemporaryDirectory() as folder:
        store = Store(folder, "holdout")
        store.migrate()
        for source, passage in corpus.items():
            upload(store, source=source, title=source, service="holdout", effective_at="2025-06-01T00:00:00Z",
                   filename="passage.txt", mime="text/plain", raw=passage.encode())
        while perform_one(store):
            pass
        with store.connection() as db:
            assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == len(corpus)
        for case in data["cases"]:
            gold = set(case["evidence"])
            for mode, rows in results.items():
                if mode == "minilm":
                    assert model is not None
                    scores = matrix @ model.encode([case["query"]])[0]
                    picked = [names[index] for index in (-scores).argsort(kind="stable")[:5]]
                else:
                    matches = search(store, Question(case["query"], mode=mode))["matches"]
                    picked = [match["source"] for match in matches]
                rows.append({
                    "id": case["id"], "group": case["group"], "picked": picked, "gold": sorted(gold),
                    "recall": len(gold.intersection(picked)) / len(gold),
                    "rr": next((1 / rank for rank, source in enumerate(picked, 1) if source in gold), 0),
                })
    return {"version": data["version"], "sha256": hashlib.sha256(raw).hexdigest(),
            "documents": len(corpus), "distractors": len(data["distractors"]),
            "learned_model_revision": REVISION if model else None, "cases": len(data["cases"]),
            "modes": {mode: {"recall_at_5": round(mean(row["recall"] for row in rows), 5),
                             "mrr": round(mean(row["rr"] for row in rows), 5), "results": rows}
                      for mode, rows in results.items()}}


def evaluate_capacity() -> dict[str, Any]:
    """Measure ingestion from 3,900 to the 4,000-passage cap and search at the cap."""
    import platform
    import sqlite3

    write_ms: list[float] = []
    search_ms: list[float] = []
    rounds = 24
    with TemporaryDirectory() as folder:
        from app.ingest import delete_document

        store = Store(folder, "capacity")
        store.migrate()

        def add(index: int) -> str:
            lines = [f"Service log entry {index}-{line}. The scheduler restarted the reconcile task. "
                     "Review the queue delay and upstream maintenance window." for line in range(100)]
            payload = "\n\n".join(lines).encode()
            job = upload(store, source=f"runbook-{index}", title=f"Runbook {index}", service="scheduler",
                         effective_at="2025-06-01T00:00:00Z", filename="runbook.txt", mime="text/plain", raw=payload)
            assert perform_one(store)
            return job["document_id"]

        for number in range(39):
            add(number)
        for iteration in range(rounds):
            started = time.perf_counter()
            last = add(39 + iteration)
            write_ms.append((time.perf_counter() - started) * 1000)
            with store.connection() as db:
                assert db.execute("SELECT count(*) FROM chunks").fetchone()[0] == 4000
            for query in ("scheduler restart maintenance", "upstream delay reconcile task"):
                started = time.perf_counter()
                assert search(store, Question(query, mode="hybrid"))["matches"]
                search_ms.append((time.perf_counter() - started) * 1000)
            delete_document(store, last)
    return {"corpus_passages": 4000, "ingest_document_passages": 100, "mode": "hybrid",
            "platform": f"{platform.system()} {platform.machine()}", "python": platform.python_version(),
            "sqlite": sqlite3.sqlite_version,
            **{name: {"samples": len(values), "p50_ms": percentile(values, .5), "p95_ms": percentile(values, .95)}
               for name, values in (("search", search_ms), ("upload_and_ingest", write_ms))}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-dir", type=Path)
    parser.add_argument("--capacity", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.capacity and args.model_dir:
        parser.error("Choose either the capacity check or the learned baseline.")
    model = MiniLM(args.model_dir) if args.model_dir else None
    report = (evaluate_capacity() if args.capacity
              else evaluate_holdout(ROOT / "data" / "benchmark-holdout-v1.json", model))
    if args.model_dir:
        report["model_sha256"] = hashlib.sha256((args.model_dir / "model.onnx").read_bytes()).hexdigest()
    args.output.write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
