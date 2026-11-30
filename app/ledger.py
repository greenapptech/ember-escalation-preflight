"""Persistent SQLite spend ledger and JSONL submission trace writer for Escalation Preflight.

Enforces the hard stop at BUDGET_STOP_USD ($9.00 default, keeping a $1 buffer under the $10 cap).
Persists across process restarts, keeps mock runs (MOCK_LLM=1) separate from live runs (MOCK_LLM=0),
and writes live JSONL traces to traces/trace-YYYYMMDD.jsonl.
"""
from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from app.config import Settings, get_settings


class BudgetExhausted(RuntimeError):
    """Raised when cumulative API spend plus estimated call spend reaches BUDGET_STOP_USD."""


class SpendLedger:
    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self.db_path = Path(self.settings.db_path)
        self.traces_dir = Path(self.settings.traces_dir)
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
        self.traces_dir.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS ledger_calls (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts TEXT NOT NULL,
                    ticket_id TEXT NOT NULL,
                    call_index INTEGER NOT NULL,
                    kind TEXT NOT NULL,
                    prompt_tokens INTEGER NOT NULL,
                    cached_tokens INTEGER NOT NULL,
                    completion_tokens INTEGER NOT NULL,
                    cost_usd REAL NOT NULL,
                    latency_ms REAL NOT NULL,
                    model TEXT NOT NULL,
                    cached_hit INTEGER NOT NULL DEFAULT 0,
                    is_mock INTEGER NOT NULL DEFAULT 0
                )
                """
            )
            try:
                conn.execute("ALTER TABLE ledger_calls ADD COLUMN is_mock INTEGER NOT NULL DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            conn.commit()
        self._initialized = True

    def compute_cost_usd(
        self,
        prompt_tokens: int,
        completion_tokens: int,
        cached_tokens: int = 0,
    ) -> float:
        """Compute exact USD cost using Meta Muse Ember standard and long-context (>200K) tiers."""
        prompt_tokens = max(0, int(prompt_tokens))
        cached_tokens = max(0, min(int(cached_tokens), prompt_tokens))
        uncached_prompt = prompt_tokens - cached_tokens
        completion_tokens = max(0, int(completion_tokens))

        if prompt_tokens > self.settings.long_context_threshold_tokens:
            in_rate = self.settings.price_long_input_per_m
            cache_rate = self.settings.price_long_cached_per_m
            out_rate = self.settings.price_long_output_per_m
        else:
            in_rate = self.settings.price_input_per_m
            cache_rate = self.settings.price_cached_input_per_m
            out_rate = self.settings.price_output_per_m

        cost = (
            (uncached_prompt / 1_000_000.0) * in_rate
            + (cached_tokens / 1_000_000.0) * cache_rate
            + (completion_tokens / 1_000_000.0) * out_rate
        )
        return round(cost, 8)

    def cumulative_spend_usd(self) -> float:
        if not self.db_path.exists():
            return 0.0
        with self._lock:
            self._ensure_db()
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT COALESCE(SUM(cost_usd), 0.0) AS total FROM ledger_calls WHERE is_mock = 0"
                ).fetchone()
                return float(row["total"]) if row else 0.0

    def assert_can_spend(self, estimated_usd: float = 0.0005) -> None:
        current = self.cumulative_spend_usd()
        if current + estimated_usd >= self.settings.budget_stop_usd:
            raise BudgetExhausted(
                f"Budget stop reached: cumulative=${current:.6f} + estimated=${estimated_usd:.6f} "
                f">= stop=${self.settings.budget_stop_usd:.2f} (hard cap ${self.settings.budget_hard_cap_usd:.2f})"
            )

    def record_call(
        self,
        *,
        ticket_id: str,
        call_index: int,
        kind: str,
        prompt_tokens: int,
        cached_tokens: int,
        completion_tokens: int,
        cost_usd: float,
        latency_ms: float,
        model: str,
        messages: list[dict[str, Any]],
        tool_calls: list[dict[str, Any]] | None = None,
        tool_results: list[dict[str, Any]] | None = None,
        response_payload: Any = None,
        cached_hit: bool = False,
        is_mock: bool | None = None,
        status_code: int | None = None,
        error_body: str | None = None,
        reasoning_effort: str | None = None,
    ) -> float:
        now_utc = datetime.datetime.now(datetime.timezone.utc)
        ts_iso = now_utc.isoformat()
        date_str = now_utc.strftime("%Y%m%d")
        mock_flag = self.settings.mock_llm if is_mock is None else bool(is_mock)

        with self._lock:
            self._ensure_db()
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO ledger_calls (
                        ts, ticket_id, call_index, kind,
                        prompt_tokens, cached_tokens, completion_tokens,
                        cost_usd, latency_ms, model, cached_hit, is_mock
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ts_iso,
                        ticket_id,
                        call_index,
                        kind,
                        prompt_tokens,
                        cached_tokens,
                        completion_tokens,
                        cost_usd,
                        round(latency_ms, 2),
                        model,
                        1 if cached_hit else 0,
                        1 if mock_flag else 0,
                    ),
                )
                conn.commit()

            trace_filename = f"mock-trace-{date_str}.jsonl" if mock_flag else f"trace-{date_str}.jsonl"
            trace_file = self.traces_dir / trace_filename
            trace_record: dict[str, Any] = {
                "ts": ts_iso,
                "ticket_id": ticket_id,
                "call_index": call_index,
                "kind": kind,
                "model": model,
                "reasoning_effort": reasoning_effort,
                "is_mock": mock_flag,
                "cached_hit": cached_hit,
                "usage": {
                    "prompt_tokens": prompt_tokens,
                    "cached_tokens": cached_tokens,
                    "completion_tokens": completion_tokens,
                },
                "cost_usd": cost_usd,
                "latency_ms": round(latency_ms, 2),
                "messages": messages,
                "tool_calls": tool_calls or [],
                "tool_results": tool_results or [],
                "response": response_payload,
            }
            if status_code is not None or kind == "error":
                trace_record["status_code"] = status_code
            if error_body is not None or kind == "error":
                trace_record["error_body"] = error_body or ""
            with open(trace_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(trace_record, ensure_ascii=False) + "\n")

        return cost_usd

    def get_summary(self, include_mock: bool = False) -> dict[str, Any]:
        if not self.db_path.exists():
            return {
                "model_id": self.settings.model_id,
                "cumulative_spend_usd": 0.0,
                "budget_stop_usd": self.settings.budget_stop_usd,
                "budget_hard_cap_usd": self.settings.budget_hard_cap_usd,
                "remaining_until_stop_usd": self.settings.budget_stop_usd,
                "remaining_until_cap_usd": self.settings.budget_hard_cap_usd,
                "total_calls": 0,
                "mock_calls": 0,
                "calls_today": 0,
                "tickets_checked": 0,
                "total_prompt_tokens": 0,
                "total_cached_tokens": 0,
                "cached_token_share": 0.0,
                "total_completion_tokens": 0,
            }
        today_prefix = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        where_clause = "" if include_mock else "WHERE is_mock = 0"
        today_where = "WHERE ts LIKE ?" if include_mock else "WHERE is_mock = 0 AND ts LIKE ?"
        with self._lock:
            self._ensure_db()
            with self._connect() as conn:
                row = conn.execute(
                    f"""
                    SELECT
                        COUNT(*) AS total_calls,
                        COALESCE(SUM(cost_usd), 0.0) AS cumulative_spend_usd,
                        COALESCE(SUM(prompt_tokens), 0) AS total_prompt_tokens,
                        COALESCE(SUM(cached_tokens), 0) AS total_cached_tokens,
                        COALESCE(SUM(completion_tokens), 0) AS total_completion_tokens,
                        COUNT(DISTINCT ticket_id) AS tickets_checked
                    FROM ledger_calls
                    {where_clause}
                    """
                ).fetchone()
                today_row = conn.execute(
                    f"SELECT COUNT(*) AS calls_today FROM ledger_calls {today_where}",
                    (f"{today_prefix}%",),
                ).fetchone()
                mock_row = conn.execute(
                    "SELECT COUNT(*) AS mock_calls FROM ledger_calls WHERE is_mock = 1"
                ).fetchone()

        spent = float(row["cumulative_spend_usd"]) if row else 0.0
        prompt_tok = int(row["total_prompt_tokens"]) if row else 0
        cached_tok = int(row["total_cached_tokens"]) if row else 0
        return {
            "model_id": self.settings.model_id,
            "cumulative_spend_usd": round(spent, 6),
            "budget_stop_usd": self.settings.budget_stop_usd,
            "budget_hard_cap_usd": self.settings.budget_hard_cap_usd,
            "remaining_until_stop_usd": round(max(0.0, self.settings.budget_stop_usd - spent), 6),
            "remaining_until_cap_usd": round(max(0.0, self.settings.budget_hard_cap_usd - spent), 6),
            "total_calls": int(row["total_calls"]) if row else 0,
            "mock_calls": int(mock_row["mock_calls"]) if mock_row else 0,
            "calls_today": int(today_row["calls_today"]) if today_row else 0,
            "tickets_checked": int(row["tickets_checked"]) if row else 0,
            "total_prompt_tokens": prompt_tok,
            "total_cached_tokens": cached_tok,
            "cached_token_share": round(cached_tok / prompt_tok, 4) if prompt_tok > 0 else 0.0,
            "total_completion_tokens": int(row["total_completion_tokens"]) if row else 0,
        }

    def export_bundle(self, output_path: str | None = None, include_mock: bool = False) -> dict[str, Any]:
        summary = self.get_summary(include_mock=include_mock)
        calls: list[dict[str, Any]] = []
        if self.db_path.exists():
            where_clause = "" if include_mock else "WHERE is_mock = 0"
            with self._lock:
                self._ensure_db()
                with self._connect() as conn:
                    rows = conn.execute(f"SELECT * FROM ledger_calls {where_clause} ORDER BY id ASC").fetchall()
                    calls = [dict(r) for r in rows]

        bundle = {
            "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "summary": summary,
            "calls": calls,
        }
        out_file = Path(output_path) if output_path else (self.traces_dir / "ledger_export.json")
        out_file.parent.mkdir(parents=True, exist_ok=True)
        out_file.write_text(json.dumps(bundle, indent=2), encoding="utf-8")
        return bundle


def main() -> None:
    parser = argparse.ArgumentParser(description="Escalation Preflight Spend Ledger & Trace Exporter")
    parser.add_argument("action", choices=["export", "summary"], default="export", nargs="?")
    parser.add_argument("--out", default="traces/ledger_export.json", help="Export JSON destination")
    parser.add_argument("--include-mock", action="store_true", help="Include MOCK_LLM=1 calls in summary/export")
    args = parser.parse_args()

    ledger = SpendLedger()
    if args.action == "summary":
        print(json.dumps(ledger.get_summary(include_mock=args.include_mock), indent=2))
    else:
        bundle = ledger.export_bundle(args.out, include_mock=args.include_mock)
        print(f"Exported {len(bundle['calls'])} ledger calls to {args.out}")
        print(json.dumps(bundle["summary"], indent=2))


if __name__ == "__main__":
    main()
