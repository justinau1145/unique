from __future__ import annotations

import logging
import os
import random
import sqlite3
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)

ROOT_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
DEFAULT_DB_PATH = Path(os.getenv("WG_DB_PATH", DATA_DIR / "wealth_graph.db"))
SEC_USER_AGENT = os.getenv("SEC_USER_AGENT", "WealthGraphCaseStudy/0.1 (contact@example.com)")


def connect_db(db_path: Path = DEFAULT_DB_PATH) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    schema = (ROOT_DIR / "schema.sql").read_text(encoding="utf-8")
    conn.executescript(schema)
    return conn


def query_all(conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


@dataclass
class FetchResult:
    url: str
    status_code: int | None
    text: str | None
    retrieved_at: str
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status_code is not None and 200 <= self.status_code < 300 and self.text is not None


class HttpClient:
    """HTTP client with rate limiting backed by SQLite raw_documents cache"""

    def __init__(self, conn: sqlite3.Connection, timeout: float = 15.0, max_retries: int = 3) -> None:
        self.conn = conn
        self.timeout = timeout
        self.max_retries = max_retries
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": SEC_USER_AGENT})
        self._last_host_call: dict[str, float] = {}

    def _throttle(self, url: str) -> None:
        host = urlparse(url).netloc.lower()
        if host.endswith("sec.gov") or host.endswith("google.com") or host.endswith("ny.gov"):
            min_gap = 0.15
        else:
            min_gap = 0.3
        wait = min_gap - (time.monotonic() - self._last_host_call.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
        self._last_host_call[host] = time.monotonic()

    def get(
        self,
        url: str,
        *,
        source_name: str,
        entity_key: str,
        use_cache: bool = True,
        timeout: float | None = None,
        retries: int | None = None,
    ) -> FetchResult:
        if use_cache:
            row = self.conn.execute(
                "SELECT http_status, raw_payload, retrieved_at, error_message FROM raw_documents "
                "WHERE source_name = ? AND entity_key = ? AND source_url = ?",
                (source_name, entity_key, url),
            ).fetchone()
            if row and row["raw_payload"] is not None and row["http_status"] is not None and 200 <= row["http_status"] < 300:
                return FetchResult(url, row["http_status"], row["raw_payload"], row["retrieved_at"], row["error_message"])

        req_timeout = self.timeout if timeout is None else timeout
        max_retries = self.max_retries if retries is None else retries
        last_err: str | None = None
        for attempt in range(max_retries + 1):
            self._throttle(url)
            retrieved_at = datetime.now(timezone.utc).isoformat()
            try:
                resp = self.session.get(url, timeout=req_timeout)
                if resp.status_code in (429, 500, 502, 503, 504) and attempt < max_retries:
                    time.sleep((2**attempt) + random.uniform(0.1, 0.5))
                    continue
                payload = resp.text if 200 <= resp.status_code < 400 else None
                err = None if resp.ok else f"HTTP {resp.status_code}"
                self._save_raw(source_name, entity_key, url, retrieved_at, resp.status_code, payload, err)
                return FetchResult(url, resp.status_code, payload, retrieved_at, err)
            except requests.RequestException as exc:
                last_err = str(exc)
                if attempt < max_retries:
                    time.sleep((2**attempt) + random.uniform(0.1, 0.5))
                    continue

        retrieved_at = datetime.now(timezone.utc).isoformat()
        self._save_raw(source_name, entity_key, url, retrieved_at, None, None, last_err)
        return FetchResult(url, None, None, retrieved_at, last_err)

    def _save_raw(
        self,
        source_name: str,
        entity_key: str,
        url: str,
        retrieved_at: str,
        status: int | None,
        payload: str | None,
        err: str | None,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO raw_documents (source_name, entity_key, source_url, retrieved_at, http_status, raw_payload, error_message)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_name, entity_key, source_url) DO UPDATE SET
                retrieved_at = excluded.retrieved_at,
                http_status = excluded.http_status,
                raw_payload = excluded.raw_payload,
                error_message = excluded.error_message
            """,
            (source_name, entity_key, url, retrieved_at, status, payload, err),
        )
        self.conn.commit()
