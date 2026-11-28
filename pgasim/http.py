"""Small HTTP layer: throttled GETs with retry, plus a gzip-JSON disk cache.

Every raw response we depend on is cached under data/raw/<source>/... so that processed data can be
rebuilt offline and identically.
"""
from __future__ import annotations

import gzip
import json
import threading
import time
from pathlib import Path
from typing import Any

import requests

REPO = Path(__file__).resolve().parent.parent
RAW = REPO / "data" / "raw"

_UA = "pgasim-research/0.1"


class Throttle:
    """Thread-safe minimum spacing between requests."""

    def __init__(self, per_second: float):
        self.gap = 1.0 / per_second
        self._lock = threading.Lock()
        self._next = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            t = max(now, self._next)
            self._next = t + self.gap
        if t > now:
            time.sleep(t - now)


class Client:
    def __init__(self, base: str, per_second: float = 5.0, timeout: float = 30.0):
        self.base = base.rstrip("/")
        self.throttle = Throttle(per_second)
        self.timeout = timeout
        self.session = requests.Session()
        self.session.headers["User-Agent"] = _UA
        self.session.headers["Accept"] = "application/json"

    def get(self, path: str, params: dict | None = None, retries: int = 8) -> Any:
        url = path if path.startswith("http") else f"{self.base}/{path.lstrip('/')}"
        delay = 0.5
        for attempt in range(retries):
            self.throttle.wait()
            try:
                r = self.session.get(url, params=params, timeout=self.timeout)
            except requests.RequestException:
                if attempt == retries - 1:
                    raise
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code == 429 or r.status_code >= 500:
                if attempt == retries - 1:
                    r.raise_for_status()
                time.sleep(delay)
                delay *= 2
                continue
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json()
        raise RuntimeError("unreachable")


def cache_path(*parts: str) -> Path:
    # append, never with_suffix: that would cut tickers such as "KXPGA-25-J.S" at the dot
    p = RAW.joinpath(*parts)
    return p.with_name(p.name + ".json.gz")


def read_cache(path: Path) -> Any | None:
    if not path.exists():
        return None
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def write_cache(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(obj, f, separators=(",", ":"), sort_keys=True)
    tmp.replace(path)


def cached(path: Path, fetch, refresh: bool = False) -> Any:
    if not refresh:
        hit = read_cache(path)
        if hit is not None:
            return hit
    obj = fetch()
    if obj is not None:
        write_cache(path, obj)
    return obj
