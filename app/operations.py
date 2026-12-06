"""In-process security limits and operational instrumentation."""
import json
import logging
import os
import time
from collections import Counter, OrderedDict, defaultdict
from threading import Lock

from .store import Problem

RATE_WINDOW = 60
MAX_RATE_KEYS = 4096


def setting(name: str, default: int) -> int:
    value = os.getenv(name, str(default))
    if not value.isascii() or not value.isdecimal() or len(value) > 5 or int(value) < 1:
        raise RuntimeError(f"{name} must be a positive integer up to 99999.")
    return int(value)


def read_only() -> bool:
    value = os.getenv("TRACEGRAPH_READ_ONLY", "0")
    if value not in {"0", "1"}:
        raise RuntimeError("TRACEGRAPH_READ_ONLY must be 0 or 1.")
    return value == "1"


class RateLimits:
    def __init__(self) -> None:
        self.lock = Lock()
        self.buckets: OrderedDict[tuple[str, ...], tuple[int, int]] = OrderedDict()

    def count(self, key: tuple[str, ...], limit: int, *, record: bool) -> None:
        slot = int(time.monotonic() // RATE_WINDOW)
        with self.lock:
            previous_slot, used = self.buckets.get(key, (slot, 0))
            if previous_slot != slot:
                used = 0
            if used >= limit:
                raise Problem(429, "rate_limited", "Too many requests. Try again within a minute.")
            if record:
                self.buckets[key] = (slot, used + 1)
                self.buckets.move_to_end(key)
                if len(self.buckets) > MAX_RATE_KEYS:
                    self.buckets.popitem(last=False)


class Metrics:
    def __init__(self) -> None:
        self.lock = Lock()
        self.requests: Counter[tuple[str, int]] = Counter()
        self.durations: defaultdict[str, float] = defaultdict(float)

    def observe(self, route: str, status: int, elapsed: float) -> None:
        with self.lock:
            self.requests[route, status] += 1
            self.durations[route] += elapsed

    def render(self) -> str:
        with self.lock:
            lines = ["# TYPE tracegraph_http_requests_total counter"]
            lines.extend(f'tracegraph_http_requests_total{{route="{route}",status="{status}"}} {count}'
                         for (route, status), count in sorted(self.requests.items()))
            lines.append("# TYPE tracegraph_http_request_seconds_total counter")
            lines.extend(f'tracegraph_http_request_seconds_total{{route="{route}"}} {seconds:.6f}'
                         for route, seconds in sorted(self.durations.items()))
            return "\n".join(lines) + "\n"


class JsonLog(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {"time": self.formatTime(record), "level": record.levelname,
                   "logger": record.name, "message": record.getMessage()}
        return json.dumps({**payload, **getattr(record, "fields", {})})


def configure_logging(level: int) -> None:
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLog())
    logging.basicConfig(level=level, handlers=[handler], force=True)
