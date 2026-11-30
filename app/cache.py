"""Request-hash SQLite response cache for Escalation Preflight.

Keys on the SHA-256 of (model, messages, tools, response_format).
Cache hits cost $0 and allow deterministic zero-cost replay in development.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings


class ResponseCache:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.db_path = Path(self.settings.db_path)
        self._lock = threading.Lock()
        self._initialized = False

    @contextlib.contextmanager
    def _connect(self):
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _ensure_db(self) -> None:
        if self._initialized and self.db_path.exists():
            return
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS llm_cache (
                    cache_key TEXT PRIMARY KEY,
                    model TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at TEXT DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            conn.commit()
        self._initialized = True

    @staticmethod
    def compute_key(
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        response_format: dict[str, Any] | None,
    ) -> str:
        canonical = json.dumps(
            {
                "model": model,
                "messages": messages,
                "tools": tools or [],
                "response_format": response_format or {},
            },
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def get(self, key: str) -> dict[str, Any] | None:
        if not self.db_path.exists():
            return None
        with self._lock:
            self._ensure_db()
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT response_json FROM llm_cache WHERE cache_key = ?", (key,)
                ).fetchone()
                if not row:
                    return None
                try:
                    return json.loads(row["response_json"])
                except Exception:
                    return None

    def set(self, key: str, model: str, response_data: dict[str, Any]) -> None:
        with self._lock:
            self._ensure_db()
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO llm_cache (cache_key, model, response_json)
                    VALUES (?, ?, ?)
                    """,
                    (key, model, json.dumps(response_data, ensure_ascii=False)),
                )
                conn.commit()
