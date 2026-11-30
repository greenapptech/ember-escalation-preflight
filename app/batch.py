"""Concurrent batch runner with metrics for Escalation Preflight.

CLI: python -m app.batch fixtures/scale --concurrency 16 --limit 1000 --no-cache
Uses asyncio.Semaphore for concurrency, respects the persistent spend ledger,
stops cleanly with a partial report if budget stop is reached, and writes batch_report.json.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path
from typing import Any

from app.agent import PreflightAgent, PreflightRunOutcome
from app.config import Settings, get_settings
from app.ledger import SpendLedger


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = int(k)
    c = min(f + 1, len(sorted_vals) - 1)
    if f == c:
        return sorted_vals[f]
    return sorted_vals[f] + (sorted_vals[c] - sorted_vals[f]) * (k - f)


def discover_ticket_dirs(root_dir: str | Path, limit: int = 1000) -> list[Path]:
    root = Path(root_dir)
    if not root.exists():
        return []
    dirs = sorted(
        [p for p in root.iterdir() if p.is_dir() and (p / "ticket.txt").exists() and (p / "session.har").exists()]
    )
    return dirs[:limit]


async def run_batch(
    fixtures_dir: str | Path,
    *,
    concurrency: int = 16,
    limit: int = 1000,
    use_cache: bool = True,
    settings: Settings | None = None,
    output_report_path: str | Path = "batch_report.json",
) -> dict[str, Any]:
    cfg = settings or get_settings()
    ledger = SpendLedger(cfg)
    agent = PreflightAgent(settings=cfg, ledger=ledger)

    ticket_dirs = discover_ticket_dirs(fixtures_dir, limit=limit)
    sem = asyncio.Semaphore(max(1, concurrency))
    outcomes: list[PreflightRunOutcome] = []
    budget_stopped = False
    t0 = time.perf_counter()

    async def _worker(t_dir: Path) -> PreflightRunOutcome | None:
        nonlocal budget_stopped
        async with sem:
            if budget_stopped:
                return None
            ticket_text = (t_dir / "ticket.txt").read_text(encoding="utf-8")
            har_text = (t_dir / "session.har").read_text(encoding="utf-8")
            sidecar_console = None
            console_path = t_dir / "console.json"
            if console_path.exists():
                try:
                    loaded_con = json.loads(console_path.read_text(encoding="utf-8"))
                    if isinstance(loaded_con, list):
                        sidecar_console = loaded_con
                    elif isinstance(loaded_con, dict) and isinstance(loaded_con.get("messages"), list):
                        sidecar_console = loaded_con["messages"]
                except Exception:
                    pass
            outcome = await agent.check_ticket(
                ticket_text=ticket_text,
                har_data=har_text,
                ticket_id=t_dir.name,
                sidecar_console=sidecar_console,
                use_cache=use_cache,
            )
            if outcome.validation_status == "budget_exceeded":
                budget_stopped = True
            if outcome.validation_errors:
                for err_msg in outcome.validation_errors:
                    print(f"[{outcome.ticket_id}] {outcome.validation_status}: {err_msg}")
            return outcome

    results = await asyncio.gather(*[_worker(d) for d in ticket_dirs])
    for r in results:
        if r is not None:
            outcomes.append(r)

    wall_time_ms = (time.perf_counter() - t0) * 1000.0
    processed = len(outcomes)
    verdict_dist: dict[str, int] = {
        "ready_to_escalate": 0,
        "needs_info": 0,
        "contradicted_by_evidence": 0,
        "none": 0,
    }
    val_passed = 0
    costs: list[float] = []
    latencies: list[float] = []
    tool_calls_list: list[int] = []
    total_prompt = 0
    total_cached = 0
    total_completion = 0
    per_ticket_rows: list[dict[str, Any]] = []

    for o in outcomes:
        v_key = o.result.verdict.value if o.result is not None else "none"
        verdict_dist[v_key] = verdict_dist.get(v_key, 0) + 1
        if o.validation_status in ("passed", "repaired"):
            val_passed += 1
        costs.append(o.cost_usd)
        latencies.append(o.latency_ms)
        tool_calls_list.append(o.tool_calls_made)
        total_prompt += o.prompt_tokens
        total_cached += o.cached_tokens
        total_completion += o.completion_tokens
        per_ticket_rows.append({
            "ticket_id": o.ticket_id,
            "verdict": v_key if v_key != "none" else None,
            "validation_status": o.validation_status,
            "validation_errors": o.validation_errors,
            "tool_rounds_used": o.tool_rounds_used,
            "cost_usd": round(o.cost_usd, 6),
            "finish_reasons": o.finish_reasons,
        })

    sorted_lat = sorted(latencies)
    total_spend = round(sum(costs), 6)
    mean_cost = round(statistics.mean(costs), 6) if costs else 0.0
    median_cost = round(statistics.median(costs), 6) if costs else 0.0
    p50_lat = round(_percentile(sorted_lat, 50.0), 2)
    p95_lat = round(_percentile(sorted_lat, 95.0), 2)
    mean_tools = round(statistics.mean(tool_calls_list), 2) if tool_calls_list else 0.0
    cached_share = round(total_cached / total_prompt, 4) if total_prompt > 0 else 0.0
    pass_rate = round(val_passed / processed, 4) if processed > 0 else 0.0

    report: dict[str, Any] = {
        "fixtures_dir": str(fixtures_dir),
        "model_id": cfg.model_id,
        "mock_llm": cfg.mock_llm,
        "reasoning_effort": {
            "tool_round": cfg.tool_round_reasoning_effort,
            "final": cfg.final_reasoning_effort,
        },
        "tool_round_reasoning_effort": cfg.tool_round_reasoning_effort,
        "final_reasoning_effort": cfg.final_reasoning_effort,
        "concurrency": concurrency,
        "use_cache": use_cache,
        "tickets_discovered": len(ticket_dirs),
        "tickets_processed": processed,
        "budget_stopped_early": budget_stopped,
        "verdict_distribution": verdict_dist,
        "validation_pass_rate": pass_rate,
        "total_spend_usd": total_spend,
        "mean_cost_per_ticket_usd": mean_cost,
        "median_cost_per_ticket_usd": median_cost,
        "p50_latency_ms": p50_lat,
        "p95_latency_ms": p95_lat,
        "wall_time_ms": round(wall_time_ms, 2),
        "mean_tool_calls_per_ticket": mean_tools,
        "total_prompt_tokens": total_prompt,
        "total_cached_tokens": total_cached,
        "total_completion_tokens": total_completion,
        "cached_token_share": cached_share,
        "tickets": per_ticket_rows,
    }

    if output_report_path:
        Path(output_report_path).write_text(json.dumps(report, indent=2), encoding="utf-8")

    return report


def format_batch_table(report: dict[str, Any]) -> str:
    vd = report["verdict_distribution"]
    lines = [
        "======================================================================",
        f" ESCALATION PREFLIGHT BATCH REPORT ({report['model_id']})",
        "======================================================================",
        f" Tickets Processed       : {report['tickets_processed']} / {report['tickets_discovered']}",
        f" Concurrency             : {report['concurrency']} workers (cache={'ON' if report['use_cache'] else 'OFF'})",
        f" Verdict Distribution    : ready={vd.get('ready_to_escalate', 0)} | needs_info={vd.get('needs_info', 0)} | contradicted={vd.get('contradicted_by_evidence', 0)}",
        f" Validation Pass Rate    : {report['validation_pass_rate'] * 100:.1f}%",
        f" Total Spend (USD)       : ${report['total_spend_usd']:.6f}",
        f" Mean Cost / Ticket      : ${report['mean_cost_per_ticket_usd']:.6f}",
        f" Median Cost / Ticket    : ${report['median_cost_per_ticket_usd']:.6f}",
        f" Latency p50 / p95       : {report['p50_latency_ms']:.2f} ms / {report['p95_latency_ms']:.2f} ms",
        f" Wall-Clock Batch Time   : {report['wall_time_ms']:.2f} ms",
        f" Mean Tool Calls/Ticket  : {report['mean_tool_calls_per_ticket']:.2f}",
        f" Cached-Token Share      : {report['cached_token_share'] * 100:.1f}%",
        "======================================================================",
    ]
    failed_tickets = [t for t in report.get("tickets", []) if t.get("validation_errors")]
    if failed_tickets:
        lines.append(" TICKETS WITH VALIDATION / EXECUTION ERRORS:")
        for t in failed_tickets:
            errs = "; ".join(t.get("validation_errors", []))
            lines.append(
                f" - {t['ticket_id']} ({t['validation_status']}, finish_reasons={t.get('finish_reasons')}): {errs}"
            )
        lines.append("======================================================================")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Escalation Preflight Concurrent Batch Runner")
    parser.add_argument("fixtures_dir", nargs="?", default="fixtures/scale", help="Directory of ticket subdirectories")
    parser.add_argument("--concurrency", type=int, default=16, help="Async concurrency semaphore limit")
    parser.add_argument("--limit", type=int, default=1000, help="Maximum tickets to check")
    parser.add_argument("--no-cache", action="store_true", help="Disable response cache for measured runs")
    parser.add_argument("--out", default="batch_report.json", help="Output JSON report path")
    args = parser.parse_args()

    report = asyncio.run(
        run_batch(
            args.fixtures_dir,
            concurrency=args.concurrency,
            limit=args.limit,
            use_cache=not args.no_cache,
            output_report_path=args.out,
        )
    )
    print(format_batch_table(report))


if __name__ == "__main__":
    main()
