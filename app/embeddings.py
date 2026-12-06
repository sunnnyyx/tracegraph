"""Local semantic retrieval using the bundled Potion model."""

import os
from functools import cache
from pathlib import Path

from .store import Problem


def semantic_available() -> bool:
    return bool(os.getenv("TRACEGRAPH_EMBEDDER_DIR"))


@cache
def load_embedder(directory: str):
    from model2vec import StaticModel

    path = Path(directory)
    if not all((path / name).is_file() for name in ("config.json", "model.safetensors", "tokenizer.json")):
        raise RuntimeError("The local embedding model files are missing.")
    model = StaticModel.from_pretrained(path, max_length=512)
    model.encode("model initialization")
    return model


def semantic_scores(chunks, question: str) -> list[tuple[str, float]]:
    directory = os.getenv("TRACEGRAPH_EMBEDDER_DIR")
    if not directory:
        raise Problem(503, "embedder_disabled", "Semantic retrieval is unavailable on this server.")
    if not chunks:
        return []
    model = load_embedder(directory)
    query = model.encode(question)
    embeddings = model.encode([chunk["passage"] for chunk in chunks.values()])
    scores = embeddings @ query
    return [(chunk_id, float(score)) for chunk_id, score in zip(chunks, scores, strict=True) if score > 0]
