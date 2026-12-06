"""Scoped retrieval, bounded graph traversal, and extractive grounded answers."""
import json
import re
import sqlite3
import time
from collections import defaultdict
from dataclasses import dataclass

from .embeddings import semantic_scores
from .store import CONFIG_VERSION, IDENTIFIER, RETRIEVAL_MODES, Problem, new_id, now, require, timestamp
from .text import ENTITY, terms, vector

CANDIDATES = 24
LIMITATION = "Investigative aid. Cited statements report what sources say and do not establish root cause."
INTENTS = (
    ("multi_hop", re.compile(rf"which (?:deployment|release|rollout) preceded (?:the )?errors in (?:incident )?({ENTITY}),? and (?:what|which) earlier incident involved (?:its|the) (?:affected )?(?:dependency|upstream)\??")),
    ("deployment", re.compile(rf"which (?:deployment|release|rollout) preceded (?:the )?errors in (?:incident )?({ENTITY})\??")),
    ("deployment", re.compile(rf"what (?:rollout|release) shipped before (?:incident )?({ENTITY}) reported errors\??")),
    ("dependency", re.compile(rf"which (?:dependency|upstream) was affected in (?:incident )?({ENTITY})\??")),
    ("impact", re.compile(rf"which earlier incident involved (?:dependency )?({ENTITY})\??")),
    ("mitigation", re.compile(rf"what (?:mitigation|workaround) does (?:runbook )?({ENTITY}) recommend\??")),
)


@dataclass(frozen=True)
class Question:
    text: str
    mode: str = "graph"
    as_of: str | None = None
    start: str | None = None
    end: str | None = None
    service: str | None = None
    k: int = 5
    budget: int = 1100

    def validate(self):
        if not 3 <= len(self.text.strip()) <= 500 or self.mode not in RETRIEVAL_MODES or not 1 <= self.k <= 10 or not 100 <= self.budget <= 2000:
            raise Problem(422, "invalid_query", "Check question length, retrieval mode, result count, and context limit.")
        if self.service is not None and not IDENTIFIER.fullmatch(self.service):
            raise Problem(422, "invalid_service", "Use a valid service identifier.")
        cutoff = timestamp(self.as_of) if self.as_of else now()
        start = timestamp(self.start) if self.start else None
        end = timestamp(self.end) if self.end else None
        if start and end and start > end:
            raise Problem(422, "invalid_range", "The start timestamp must precede the end timestamp.")
        return start, end, cutoff


SCOPE = """
    WITH eligible AS (
        SELECT c.*, v.doc_id, v.effective_at, v.ingested_at, v.title, v.service,
               v.synthetic, d.source
        FROM documents d
        JOIN versions v ON v.id = (
            SELECT id FROM versions WHERE doc_id=d.id AND effective_at<=?
            ORDER BY effective_at DESC LIMIT 1
        )
        JOIN jobs j ON j.version_id=v.id AND j.status='complete'
        JOIN chunks c ON c.version_id=v.id
        WHERE (?2 IS NULL OR v.effective_at>=?2)
          AND (?3 IS NULL OR v.effective_at<=?3)
          AND (?4 IS NULL OR v.service=?4)
    )
"""


def clock_ms(start):
    return round((time.perf_counter() - start) * 1000, 3)


def identify(question):
    normalized = " ".join(question.lower().split())
    for intent, pattern in INTENTS:
        match = pattern.fullmatch(normalized)
        if match:
            return intent, match[1]
    match = re.search(rf"(?<![\w-])({ENTITY})(?![\w-])", normalized)
    return "unsupported", match[1] if match else None


def keyword(db, scope, query_terms):
    if not query_terms:
        return []
    expression = " OR ".join(f'"{term}"' for term in dict.fromkeys(query_terms))
    return [(row["id"], -row["score"]) for row in db.execute(
        SCOPE + """SELECT e.id, bm25(passages) AS score FROM passages
                   JOIN eligible e ON e.id=passages.chunk_id WHERE passages MATCH ?5
                   ORDER BY score, e.id LIMIT ?6""",
        (*scope, expression, CANDIDATES),
    )]


def dense(chunks, question):
    query = vector(question)
    ranked = []
    for chunk in chunks.values():
        embedding = json.loads(chunk["embedding"])
        score = sum(weight * embedding.get(slot, 0) for slot, weight in query.items())
        if score > 0:
            ranked.append((chunk["id"], score))
    return sorted(ranked, key=lambda item: (-item[1], item[0]))[:CANDIDATES]


def traverse(relations, seed):
    if not seed:
        return [], {}
    adjacent = defaultdict(list)
    for edge in relations:
        adjacent[edge["subject"]].append((edge["object"], edge))
        if edge["predicate"] != "mitigation":
            adjacent[edge["object"]].append((edge["subject"], edge))
    frontier: dict[str, list[dict[str, str]]] = {seed: []}
    seen, results, paths = {seed}, [], {}
    for depth in (1, 2):
        following: dict[str, list[dict[str, str]]] = {}
        for entity, path in sorted(frontier.items()):
            for other, edge in adjacent[entity][:12]:
                chunk = edge["chunk_id"]
                step = {key: edge[key] for key in ("subject", "predicate", "object", "chunk_id")}
                edge_path = [*path, step]
                if chunk not in paths:
                    paths[chunk] = edge_path
                    results.append((chunk, 1 / depth))
                    if len(results) >= CANDIDATES:
                        return results, paths
                if other not in seen and len(following) < 16 and edge["predicate"] != "mitigation":
                    following.setdefault(other, edge_path)
        seen.update(following)
        frontier = following
    return results, paths


def fuse(routes):
    scores: defaultdict[str, float] = defaultdict(float)
    for name, ranking in routes.items():
        weight = 2.25 if name == "graph" else 1
        for rank, (chunk, _) in enumerate(ranking, 1):
            scores[chunk] += weight / (30 + rank)
    order = sorted(scores, key=lambda chunk: (-scores[chunk], chunk))
    return order, scores


def passage_origin(chunk):
    return {
        "chunk_id": chunk["id"],
        "document_id": chunk["doc_id"],
        "version_id": chunk["version_id"],
        "source": chunk["source"],
        "title": chunk["title"],
        "effective_at": chunk["effective_at"],
        "ingested_at": chunk["ingested_at"],
        "synthetic": bool(chunk["synthetic"]),
        "heading": chunk["heading"],
        "page": chunk["page"],
    }


def citation(edge, chunk):
    return {**passage_origin(chunk), "line": edge["line"], "quote": edge["quote"]}


def generate(intent, seed, relations, selected, chunks):
    scoped = defaultdict(list)
    for fact in relations:
        scoped[fact["subject"], fact["predicate"]].append(fact)
    claims = []

    def read(subject, predicate):
        candidates = scoped[subject, predicate]
        values = {row["object"] for row in candidates}
        supported: dict[str, sqlite3.Row] = {}
        for edge in candidates:
            if edge["chunk_id"] in selected:
                supported.setdefault(edge["object"], edge)
        if set(supported) != values or not supported:
            raise LookupError
        for obj, edge in sorted(supported.items()):
            claims.append({
                "fact": [subject, predicate, obj],
                "text": edge["quote"],
                "citations": [citation(edge, chunks[edge["chunk_id"]])],
            })
        return set(supported)

    try:
        if intent == "unsupported":
            return [], "unsupported_question"
        if intent == "multi_hop":
            predecessor = read(seed, "deployment")
            dependencies = read(seed, "dependency")
            if len(predecessor) != 1:
                return claims, "conflict"
            for dependency in sorted(dependencies):
                read(dependency, "impact")
            return claims, "answered"
        values = read(seed, intent)
        single_valued = intent in {"deployment", "mitigation"}
        return claims, "conflict" if single_valued and len(values) > 1 else "answered"
    except LookupError:
        return [], "insufficient_evidence"


def validate(claims, selected, chunks):
    for claim in claims:
        if not claim["citations"]:
            return False
        for item in claim["citations"]:
            chunk_id = item["chunk_id"]
            if chunk_id not in selected:
                return False
            chunk = chunks[chunk_id]
            line = item["line"] - chunk["first_line"]
            lines = chunk["passage"].splitlines()
            if not (0 <= line < len(lines) and item["quote"] == lines[line].strip()
                    and item["quote"] == claim["text"] and item["document_id"] == chunk["doc_id"]
                    and item["version_id"] == chunk["version_id"]):
                return False
    return True


def retrieve(db, question, scope, *, with_relations=False):
    phase = time.perf_counter()
    chunks = {row["id"]: row for row in db.execute(SCOPE + "SELECT * FROM eligible", scope)}
    relations = list(db.execute(
        SCOPE + """SELECT r.* FROM relations r JOIN eligible e ON e.id=r.chunk_id
                   ORDER BY e.effective_at DESC, e.source, e.ordinal, r.line""", scope
    )) if with_relations or question.mode == "graph" else []
    intent, seed = identify(question.text)
    timing = {"scope": clock_ms(phase)}
    routes, paths = {}, {}
    if question.mode in ("keyword", "hybrid", "graph", "semantic"):
        phase = time.perf_counter()
        routes["keyword"] = keyword(db, scope, terms(question.text))
        timing["keyword"] = clock_ms(phase)
    if question.mode in ("vector", "hybrid", "graph"):
        phase = time.perf_counter()
        routes["vector"] = dense(chunks, question.text)
        timing["vector"] = clock_ms(phase)
    if question.mode == "semantic":
        phase = time.perf_counter()
        routes["semantic"] = sorted(semantic_scores(chunks, question.text),
                                    key=lambda item: (-item[1], item[0]))[:CANDIDATES]
        timing["semantic"] = clock_ms(phase)
    if question.mode == "graph":
        phase = time.perf_counter()
        routes["graph"], paths = traverse(relations, seed)
        timing["graph"] = clock_ms(phase)
    phase = time.perf_counter()
    order, scores = fuse(routes)
    selection, remaining, seen = [], question.budget, set()
    for chunk_id in order:
        chunk = chunks[chunk_id]
        # Preserve separate citations for independent documents.
        key = (chunk["doc_id"], " ".join(chunk["passage"].split()))
        if chunk["tokens"] <= remaining and key not in seen:
            selection.append(chunk_id)
            seen.add(key)
            remaining -= chunk["tokens"]
            if len(selection) == question.k:
                break
    timing["fusion"] = clock_ms(phase)
    trace = {
        "intent": intent,
        "routes": {name: [{"chunk_id": chunk, "score": round(score, 7), "rank": rank}
                          for rank, (chunk, score) in enumerate(rows, 1)] for name, rows in routes.items()},
        "selected": [{"chunk_id": chunk, "source": chunks[chunk]["source"], "effective_at": chunks[chunk]["effective_at"],
                      "score": round(scores[chunk], 7)} for chunk in selection],
        "graph_paths": paths,
        "context_token_estimate": question.budget - remaining,
        "latency_ms": timing,
        "cost_usd": 0,
        "provider_tokens": None,
        "config": CONFIG_VERSION,
    }
    return chunks, relations, trace, seed


def search(store, question):
    start, end, cutoff = question.validate()
    started = time.perf_counter()
    with store.connection() as db:
        chunks, _, trace, _ = retrieve(db, question, (cutoff, start, end, question.service))
        matches = []
        for candidate in trace["selected"]:
            chunk = chunks[candidate["chunk_id"]]
            matches.append({
                **passage_origin(chunk),
                "first_line": chunk["first_line"],
                "last_line": chunk["last_line"],
                "passage": chunk["passage"],
                "score": candidate["score"],
            })
    trace["latency_ms"]["pipeline"] = clock_ms(started)
    return {
        "workspace": store.workspace, "mode": question.mode, "matches": matches, "trace": trace,
        "filters": {"as_of": cutoff, "start": start, "end": end, "service": question.service},
    }


def investigate(store, actor, question, *, persist=True):
    start, end, cutoff = question.validate()
    scope = (cutoff, start, end, question.service)
    begin = time.perf_counter()
    with store.connection(write=persist) as db:
        chunks, relations, trace, seed = retrieve(db, question, scope, with_relations=True)
        selection = [item["chunk_id"] for item in trace["selected"]]
        phase = time.perf_counter()
        selected = set(selection)
        claims, outcome = generate(trace["intent"], seed, relations, selected, chunks)
        if not validate(claims, selected, chunks):
            claims, outcome = [], "citation_validation_failed"
        answer = " ".join(claim["text"] for claim in claims)
        if outcome == "conflict":
            answer = "Retrieved sources disagree. " + answer
        elif not claims:
            answer = "I couldn’t establish an answer from the available passages."
        trace["latency_ms"].update(answer=clock_ms(phase), pipeline=clock_ms(begin))
        result = {
            "id": new_id(), "workspace": store.workspace, "mode": question.mode, "answer": answer,
            "abstained": not claims, "outcome": outcome, "claims": claims,
            "uncertainty": "conflicting_evidence" if outcome == "conflict" else ("insufficient_support" if not claims else "source_report"),
            "reasoning_summary": f"Selected {len(selection)} passages with {question.mode} retrieval and checked each cited line.",
            "filters": {"as_of": cutoff, "start": start, "end": end, "service": question.service},
            "trace": trace, "limitation": LIMITATION,
        }
        if persist:
            db.execute("INSERT INTO queries VALUES(?,?,?,?)", (result["id"], actor, now(), json.dumps(result)))
            source_ids = {
                chunks[item["chunk_id"]]["doc_id"]
                for ranking in trace["routes"].values() for item in ranking
            }
            db.executemany("INSERT INTO query_sources VALUES(?,?)", [(result["id"], doc_id) for doc_id in source_ids])
        return result


def query_result(store, query_id, actor):
    with store.connection() as db:
        return json.loads(require(db.execute(
            "SELECT result FROM queries WHERE id=? AND actor=?", (query_id, actor)
        ).fetchone())["result"])


def feedback(store, query_id, actor, label, note):
    item = new_id()
    with store.connection(write=True) as db:
        require(db.execute("SELECT id FROM queries WHERE id=? AND actor=?", (query_id, actor)).fetchone())
        db.execute("INSERT INTO feedback VALUES(?,?,?,?,?,?)", (item, query_id, actor, label, note, now()))
    return {"id": item, "query_id": query_id, "label": label}
