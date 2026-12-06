"""Deterministic text features, bounded passages, and relation extraction."""
from dataclasses import dataclass
import hashlib
import math
import re
from collections import Counter, defaultdict

from .store import Problem

STOP = set("a an and are as at be by did do does for from had has have in into is it of on or that the to was were what when where which who with".split())
ALIASES = {
    "rollout": "deployment", "release": "deployment", "shipped": "deployment",
    "upstream": "dependency", "deps": "dependency", "workaround": "mitigation",
}
ENTITY = r"[a-z][a-z0-9]*(?:-[a-z0-9]+){1,5}"
PATTERNS = {
    "deployment": re.compile(rf"Deployment ({ENTITY}) preceded errors in incident ({ENTITY})\."),
    "dependency": re.compile(rf"Incident ({ENTITY}) affected dependency ({ENTITY})\."),
    "impact": re.compile(rf"Dependency ({ENTITY}) was involved in earlier incident ({ENTITY})\."),
    "mitigation": re.compile(rf"Runbook ({ENTITY}) recommends mitigation ([a-z][a-z0-9 -]{{1,79}})\."),
}
FACT_PREFIX = re.compile(rf"^(Deployment|Incident|Dependency|Runbook) {ENTITY}\s+(preceded|affected|was involved|recommends)\b")


def terms(value):
    return [word for word in re.findall(r"[a-z0-9]+", value.lower()) if word not in STOP]


def vector(value):
    words = terms(value)
    words = [ALIASES.get(word, word) for word in words]
    features = Counter(words)
    features.update(f"{left} {right}" for left, right in zip(words, words[1:]))
    buckets: defaultdict[int, float] = defaultdict(float)
    for token, frequency in features.items():
        raw = hashlib.blake2s(token.encode(), digest_size=2).digest()
        slot = int.from_bytes(raw, "big")
        buckets[slot % 512] += (1 if slot & 512 else -1) * (1 + math.log(frequency))
    scale = math.sqrt(sum(weight * weight for weight in buckets.values())) or 1
    return {str(slot): weight / scale for slot, weight in buckets.items() if weight}


@dataclass(frozen=True)
class Passage:
    text: str
    page: int | None
    first_line: int
    last_line: int
    start: int
    end: int
    heading: str


def passages(pages, *, markdown=False, target=720):
    heading: list[tuple[int, str]] = []
    for page, text in pages:
        lines = text.splitlines(keepends=True)
        start = 0
        block: list[str] = []
        block_start = first = 0
        for line_no, raw in enumerate(lines, 1):
            content = raw.rstrip("\r\n")
            trimmed = content.strip()
            match = re.match(r"^(#{1,6}) (.+)$", trimmed) if markdown else None
            if block and (not trimmed or match or start + len(content) - block_start > target):
                value = "".join(block).rstrip("\r\n")
                yield Passage(value, page, first, line_no - 1, block_start, block_start + len(value), " / ".join(title for _, title in heading))
                block = []
            if match:
                level = len(match[1])
                heading = [(depth, title) for depth, title in heading if depth < level]
                heading.append((level, match[2][:160]))
            elif trimmed:
                if len(content) > target:
                    for offset in range(0, len(content), target):
                        value = content[offset:offset + target]
                        yield Passage(value, page, line_no, line_no, start + offset, start + offset + len(value), " / ".join(title for _, title in heading))
                else:
                    if not block:
                        block_start, first = start, line_no
                    block.append(raw)
            start += len(raw)
        if block:
            value = "".join(block).rstrip("\r\n")
            yield Passage(value, page, first, len(lines), block_start, block_start + len(value), " / ".join(title for _, title in heading))


def facts(passage):
    for number, raw in enumerate(passage.text.splitlines(), passage.first_line):
        line = raw.strip()
        for predicate, pattern in PATTERNS.items():
            match = pattern.fullmatch(line)
            if match:
                left, right = match.groups()
                subject, obj = (right, left) if predicate == "deployment" else (left, right)
                yield subject, predicate, obj, line, number
                break
        else:
            if FACT_PREFIX.match(line) and len(line) < 200:
                raise Problem(422, "malformed_relation", "A recognized evidence line has invalid syntax.")
