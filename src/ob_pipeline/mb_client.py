"""Metabase REST client: read-only, rate limited, cached on disk. No network in tests (inject `post`)."""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import date
from pathlib import Path
from typing import Callable

import httpx

from . import config


class SqlGuardError(ValueError):
    pass


_FORBIDDEN = re.compile(r"\b(insert|update|delete|drop|alter|create|grant|revoke|truncate|copy|call|execute|merge|vacuum|"
                        r"set|into|pg_sleep|lo_import|lo_export)\b", re.I)


def assert_single_select(sql: str) -> str:
    """Reject anything that is not exactly one read-only SELECT statement."""
    s = re.sub(r"--[^\n]*", " ", sql)
    s = re.sub(r"/\*.*?\*/", " ", s, flags=re.S).strip()
    s = s.rstrip(";").strip()
    if ";" in s:
        raise SqlGuardError("multiple statements are not allowed")
    if not re.match(r"(?is)^select\b", s):
        raise SqlGuardError("only a single SELECT is allowed")
    # strip string literals before keyword scan so 'update' as data does not trip the guard
    scan = re.sub(r"'(?:[^']|'')*'", "''", s)
    m = _FORBIDDEN.search(scan)
    if m:
        raise SqlGuardError(f"forbidden keyword in SQL: {m.group(1).lower()}")
    return s


class RateLimiter:
    """Token bucket (burst, per-minute refill) + per-day cap (persisted) + max concurrent. Clock/sleep injectable."""

    def __init__(self, burst=30, per_min=15, per_day=2000, max_concurrent=2, clock=time.monotonic, sleep=time.sleep,
                 usage_file: Path | None = None, today: Callable[[], date] = date.today):
        self.capacity, self.rate = float(burst), per_min / 60.0
        self.tokens, self.per_day = float(burst), per_day
        self.clock, self.sleep, self.today = clock, sleep, today
        self.last = clock()
        self.sem = threading.BoundedSemaphore(max(1, max_concurrent))
        self.lock = threading.Lock()
        self.usage_file = usage_file
        self.day_count = self._load()

    def _load(self):
        if self.usage_file and self.usage_file.exists():
            d = json.loads(self.usage_file.read_text())
            if d.get("date") == str(self.today()):
                return int(d.get("count", 0))
        return 0

    def _save(self):
        if self.usage_file:
            self.usage_file.parent.mkdir(parents=True, exist_ok=True)
            self.usage_file.write_text(json.dumps({"date": str(self.today()), "count": self.day_count}))

    def acquire(self):
        """Block until a token is available; raises if the daily cap is spent. Then hold a concurrency slot (release())."""
        while True:
            with self.lock:
                if self._load_day_rollover() >= self.per_day:
                    raise RuntimeError(f"Metabase daily request cap reached ({self.per_day}); try tomorrow or raise METABASE_PER_DAY")
                now = self.clock()
                self.tokens = min(self.capacity, self.tokens + (now - self.last) * self.rate)
                self.last = now
                if self.tokens >= 1:
                    self.tokens -= 1
                    self.day_count += 1
                    self._save()
                    break
                wait = (1 - self.tokens) / self.rate if self.rate > 0 else 60
            self.sleep(wait)
        self.sem.acquire()

    def _load_day_rollover(self):
        if self.usage_file and self.usage_file.exists():
            d = json.loads(self.usage_file.read_text())
            if d.get("date") != str(self.today()):
                self.day_count = 0
        return self.day_count

    def release(self):
        self.sem.release()


def limiter_from_env() -> RateLimiter:
    g = lambda k, d: int(config.env(k) or d)
    return RateLimiter(g("METABASE_BURST", 30), g("METABASE_PER_MIN", 15), g("METABASE_PER_DAY", 2000),
                       g("METABASE_MAX_CONCURRENT", 2), usage_file=config.CACHE_DIR / "metabase" / "usage.json")


class MetabaseClient:
    def __init__(self, url=None, api_key=None, db_id=None, limiter: RateLimiter | None = None, post=None,
                 sleep=time.sleep, max_attempts=5):
        self.url = (url or config.env("METABASE_URL") or "").rstrip("/")
        self.key = api_key or config.env("METABASE_API_KEY")
        self.db_id = int(db_id or config.env("METABASE_DB_ID") or 6)
        if not (self.url and self.key):
            raise RuntimeError("METABASE_URL / METABASE_API_KEY not set")
        self.limiter = limiter or limiter_from_env()
        self._post = post or self._http_post
        self.sleep, self.max_attempts = sleep, max_attempts
        self.calls = 0

    def _http_post(self, payload):
        return httpx.post(f"{self.url}/api/dataset", json=payload, headers={"X-API-KEY": self.key}, timeout=90)

    def query(self, sql: str) -> list[dict]:
        sql = assert_single_select(sql)
        payload = {"database": self.db_id, "type": "native", "native": {"query": sql}}
        for attempt in range(self.max_attempts):
            self.limiter.acquire()
            try:
                r = self._post(payload)
                self.calls += 1
            except (httpx.TransportError, httpx.TimeoutException):
                r = None
            finally:
                self.limiter.release()
            code = getattr(r, "status_code", None)
            if r is not None and code in (200, 202):
                body = r.json()
                if body.get("error"):
                    raise RuntimeError(f"Metabase query error: {str(body['error'])[:200]}")
                cols = [c["name"] for c in body["data"]["cols"]]
                return [dict(zip(cols, row)) for row in body["data"]["rows"]]
            if r is not None and code not in (429, 500, 502, 503, 504):
                raise RuntimeError(f"Metabase HTTP {code}")
            ra = None
            if r is not None:
                try:
                    ra = float(r.headers.get("Retry-After", ""))
                except (ValueError, TypeError):
                    ra = None
            self.sleep(ra if ra is not None else min(60, 2 ** attempt))
        raise RuntimeError("Metabase request failed after retries (429/5xx/network)")

    def check(self) -> bool:
        return self.query("SELECT 1 AS ok") == [{"ok": 1}]
