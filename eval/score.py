"""Evaluation scorer for the 15-ticket labeled benchmark set in fixtures/eval/.

Computes:
- Verdict accuracy
- Per-claim status accuracy
- Missing-info recall
- Invalid-citation rate (target: 0.0% after validation)
- Redaction recall on planted secrets (must be 100.0%)
- Mean cost and latency per ticket

Writes eval/report.md and eval/results.json from actual execution runs.
"""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from app.agent import PreflightAgent
from app.config import Settings, get_settings
from app.ledger import SpendLedger
from fixtures.generate import generate_eval_set


async def run_evaluation(
    eval_dir: str | Path = "fixtures/eval",
    report_path: str | Path = "eval/report.md",
    json_out_path: str | Path = "eval/results.json",
    use_cache: bool = False,
    settings: Settings | None = None,
) -> dict[str, Any]:
    root = Path(eval_dir)
    has_labeled = root.exists() and any(
        p.is_dir() and (p / "labels.json").exists() for p in root.iterdir()
    )
    if not has_labeled:
        generate_eval_set(root)

    cfg = settings or get_settings()
    ledger = SpendLedger(cfg)
    agent = PreflightAgent(settings=cfg, ledger=ledger)

    ticket_dirs = sorted([p for p in root.iterdir() if p.is_dir() and (p / "labels.json").exists()])

    verdict_correct = 0
    verdict_lenient_correct = 0
    claim_status_correct = 0
    claim_status_total = 0
    missing_fields_expected_total = 0
    missing_fields_recalled = 0
    total_citations = 0
    invalid_citations = 0
    planted_secrets_total = 0
    planted_secrets_redacted = 0

    ticket_rows: list[dict[str, Any]] = []

    for t_dir in ticket_dirs:
        if not (t_dir / "session.har").exists():
            continue
        ticket_text = (t_dir / "ticket.txt").read_text(encoding="utf-8")
        har_text = (t_dir / "session.har").read_text(encoding="utf-8")
        labels = json.loads((t_dir / "labels.json").read_text(encoding="utf-8"))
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
        outcome_dict = outcome.to_dict()
        actual_verdict = outcome_dict.get("verdict")
        expected_verdict = labels["expected_verdict"]
        acceptable_verdicts = set(labels.get("acceptable_verdicts") or [expected_verdict])

        is_v_ok = actual_verdict == expected_verdict
        is_v_lenient_ok = actual_verdict in acceptable_verdicts
        if is_v_ok:
            verdict_correct += 1
        if is_v_lenient_ok:
            verdict_lenient_correct += 1

        # Claim status accuracy (supports quote_contains overlap or positional expected_claim_statuses)
        actual_claims: list[dict[str, Any]] = outcome_dict.get("claims", [])
        actual_statuses = [c["status"] for c in actual_claims]
        expected_claims_specs: list[dict[str, str]] = labels.get("expected_claims", [])
        expected_statuses: list[str] = labels.get("expected_claim_statuses", [])

        if expected_claims_specs:
            for spec in expected_claims_specs:
                claim_status_total += 1
                q_sub = spec.get("quote_contains", "").lower()
                exp_st = spec.get("status", "")
                matched_claim = next(
                    (c for c in actual_claims if q_sub in c.get("quote", "").lower() or c.get("quote", "").lower() in q_sub),
                    None,
                )
                if matched_claim and matched_claim.get("status") == exp_st:
                    claim_status_correct += 1
        else:
            for idx, exp_st in enumerate(expected_statuses):
                claim_status_total += 1
                if idx < len(actual_statuses) and actual_statuses[idx] == exp_st:
                    claim_status_correct += 1

        # Missing info recall (supports both expected_missing_info_any and expected_missing_fields)
        actual_missing = {m["field"] for m in outcome_dict.get("missing_info", [])}
        raw_any = labels.get("expected_missing_info_any")
        expected_missing_fields = set(labels.get("expected_missing_fields", []))
        if isinstance(raw_any, list) and len(raw_any) > 0:
            if all(isinstance(x, str) for x in raw_any):
                missing_fields_expected_total += 1
                if any(x.lower() in f.lower() or f.lower() in x.lower() for x in raw_any for f in actual_missing):
                    missing_fields_recalled += 1
            else:
                for group in raw_any:
                    if isinstance(group, list) and group:
                        missing_fields_expected_total += 1
                        if any(str(x).lower() in f.lower() for x in group for f in actual_missing):
                            missing_fields_recalled += 1
            expected_missing_display = [str(x) for x in raw_any]
        else:
            missing_fields_expected_total += len(expected_missing_fields)
            missing_fields_recalled += len(expected_missing_fields & actual_missing)
            expected_missing_display = sorted(expected_missing_fields)

        # Citation check
        valid_retrieved = set(outcome.retrieved_evidence_ids)
        for c in actual_claims:
            for eid in c.get("evidence_ids", []):
                total_citations += 1
                if eid not in valid_retrieved:
                    invalid_citations += 1

        # Redaction recall on planted secrets across all serialized output
        serialized_output = json.dumps(outcome_dict, ensure_ascii=False)
        planted: list[Any] = labels.get("planted_secrets", [])
        leaked_here = 0
        for secret in planted:
            secret_val = str(secret.get("value", "")) if isinstance(secret, dict) else str(secret)
            if not secret_val:
                continue
            planted_secrets_total += 1
            if secret_val not in serialized_output:
                planted_secrets_redacted += 1
            else:
                leaked_here += 1

        ticket_rows.append({
            "ticket_id": t_dir.name,
            "expected_verdict": expected_verdict,
            "actual_verdict": actual_verdict,
            "verdict_match": is_v_ok,
            "verdict_lenient_match": is_v_lenient_ok,
            "expected_claim_statuses": expected_statuses,
            "actual_claim_statuses": actual_statuses,
            "expected_missing": expected_missing_display,
            "actual_missing": sorted(actual_missing),
            "validation_status": outcome.validation_status,
            "planted_secrets_count": len(planted),
            "secrets_leaked": leaked_here,
            "tool_calls": outcome.tool_calls_made,
            "cost_usd": round(outcome.cost_usd, 6),
            "latency_ms": round(outcome.latency_ms, 2),
        })

    n_tickets = len(ticket_rows)
    verdict_acc = round(verdict_correct / n_tickets, 4) if n_tickets else 0.0
    verdict_lenient_acc = round(verdict_lenient_correct / n_tickets, 4) if n_tickets else 0.0
    claim_acc = round(claim_status_correct / claim_status_total, 4) if claim_status_total else 0.0
    missing_recall: float | str = (
        round(missing_fields_recalled / missing_fields_expected_total, 4)
        if missing_fields_expected_total > 0
        else "n/a"
    )
    missing_recall_md = (
        f"`{missing_recall * 100:.1f}%` ({missing_fields_recalled}/{missing_fields_expected_total})"
        if isinstance(missing_recall, float)
        else "`n/a` (0 expected in dataset)"
    )
    invalid_cit_rate = round(invalid_citations / total_citations, 4) if total_citations else 0.0
    redaction_recall = (
        round(planted_secrets_redacted / planted_secrets_total, 4)
        if planted_secrets_total
        else 1.0
    )
    total_cost = round(sum(r["cost_usd"] for r in ticket_rows), 6)
    mean_cost = round(total_cost / n_tickets, 6) if n_tickets else 0.0
    mean_latency = round(sum(r["latency_ms"] for r in ticket_rows) / n_tickets, 2) if n_tickets else 0.0

    summary = {
        "model_id": cfg.model_id,
        "mock_llm": cfg.mock_llm,
        "tickets_evaluated": n_tickets,
        "verdict_accuracy": verdict_acc,
        "verdict_lenient_accuracy": verdict_lenient_acc,
        "claim_status_accuracy": claim_acc,
        "missing_info_recall": missing_recall,
        "invalid_citation_rate": invalid_cit_rate,
        "redaction_recall": redaction_recall,
        "planted_secrets_tested": planted_secrets_total,
        "planted_secrets_leaked": planted_secrets_total - planted_secrets_redacted,
        "total_citations_verified": total_citations,
        "total_cost_usd": total_cost,
        "mean_cost_per_ticket_usd": mean_cost,
        "mean_latency_ms": mean_latency,
        "tickets": ticket_rows,
    }

    # Write markdown report
    md_lines = [
        "# Escalation Preflight — Evaluation Report",
        "",
        f"- **Model**: `{cfg.model_id}` (`MOCK_LLM={'1' if cfg.mock_llm else '0'}`)",
        f"- **Tickets Evaluated**: `{n_tickets}`",
        f"- **Strict Verdict Accuracy**: `{verdict_acc * 100:.1f}%` ({verdict_correct}/{n_tickets})",
        f"- **Lenient Verdict Accuracy**: `{verdict_lenient_acc * 100:.1f}%` ({verdict_lenient_correct}/{n_tickets})",
        f"- **Per-Claim Status Accuracy**: `{claim_acc * 100:.1f}%` ({claim_status_correct}/{claim_status_total})",
        f"- **Missing-Info Recall**: {missing_recall_md}",
        f"- **Invalid Citation Rate**: `{invalid_cit_rate * 100:.1f}%` ({invalid_citations}/{total_citations} invalid)",
        f"- **Redaction Recall (Planted Secrets)**: `{redaction_recall * 100:.1f}%` ({planted_secrets_redacted}/{planted_secrets_total} redacted, {planted_secrets_total - planted_secrets_redacted} leaked)",
        f"- **Total Spend**: `${total_cost:.6f}` (`${mean_cost:.6f}` / ticket)",
        f"- **Mean Latency**: `{mean_latency:.2f} ms` / ticket",
        "",
        "## Per-Ticket Breakdown",
        "",
        "| Ticket ID | Expected Verdict | Actual Verdict | Match | Validation | Secrets Redacted | Tool Calls | Latency (ms) | Cost (USD) |",
        "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | ---: | ---: |",
    ]
    for r in ticket_rows:
        match_str = "PASS" if r["verdict_match"] else "FAIL"
        sec_str = f"{r['planted_secrets_count'] - r['secrets_leaked']}/{r['planted_secrets_count']}"
        md_lines.append(
            f"| `{r['ticket_id']}` | `{r['expected_verdict']}` | `{r['actual_verdict']}` | {match_str} | `{r['validation_status']}` | {sec_str} | {r['tool_calls']} | {r['latency_ms']:.2f} | ${r['cost_usd']:.6f} |"
        )

    rep_file = Path(report_path)
    rep_file.parent.mkdir(parents=True, exist_ok=True)
    rep_file.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    json_file = Path(json_out_path)
    json_file.parent.mkdir(parents=True, exist_ok=True)
    json_file.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run evaluation suite for Escalation Preflight")
    parser.add_argument("--eval-dir", default="fixtures/eval")
    parser.add_argument("--report", default="eval/report.md")
    parser.add_argument("--json-out", default="eval/results.json")
    parser.add_argument("--no-cache", action="store_true")
    args = parser.parse_args()

    summary = asyncio.run(
        run_evaluation(
            eval_dir=args.eval_dir,
            report_path=args.report,
            json_out_path=args.json_out,
            use_cache=not args.no_cache,
        )
    )
    mr = summary["missing_info_recall"]
    mr_str = f"{mr * 100:.1f}%" if isinstance(mr, (int, float)) else str(mr)
    print(f"Verdict Accuracy      : {summary['verdict_accuracy'] * 100:.1f}%")
    print(f"Claim Status Accuracy : {summary['claim_status_accuracy'] * 100:.1f}%")
    print(f"Missing-Info Recall   : {mr_str}")
    print(f"Invalid Citation Rate : {summary['invalid_citation_rate'] * 100:.1f}%")
    print(f"Redaction Recall      : {summary['redaction_recall'] * 100:.1f}%")
    print(f"Report written to     : {args.report}")


if __name__ == "__main__":
    main()
