"""Agentic tool-calling loop and structured verdict repair for Escalation Preflight.

Maintains a byte-identical system prompt and tool schema prefix across all tickets
to maximize Meta Muse Ember prompt caching ($0.004/M cached input tokens).
Executes each round's tool calls concurrently via asyncio.gather, enforces
MAX_TOOL_ROUNDS = 6 and per-ticket spend cap ($0.02), validates citations,
and runs at most 1 repair attempt if validation fails.
"""
from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any

from app.cache import ResponseCache
from app.config import Settings, get_settings
from app.evidence_store import EvidenceStore
from app.har_parser import parse_har
from app.ledger import BudgetExhausted, SpendLedger
from app.llm_client import LLMClient, LLMClientError, LLMResponse
from app.redactor import TicketRedactor
from app.schemas import PreflightResult
from app.tools import TOOL_SCHEMAS, execute_tool_call
from app.validator import ValidationReport, validate_preflight_result

# Stable, byte-identical system prompt across all tickets for prompt caching
SYSTEM_PROMPT = """You are Escalation Preflight, a deterministic support-ticket verification agent powered by Muse Ember.
Your job is to verify a redacted customer support ticket against a browser HAR session using the provided tools before the ticket is escalated to engineering.

Follow these strict rules:
1. Split the customer complaint into atomic, checkable claims. Quote each claim verbatim as an exact substring of the redacted ticket text.
2. Investigate using tools BEFORE judging any claim. Plan your investigation in at most 2 tool rounds. Make all independent tool calls in parallel in the same round (e.g. call get_session_stats, list_failed_requests, and get_console_errors together).
3. Mark a claim 'supported' or 'contradicted' ONLY with specific evidence_ids (e.g. R0001, C0000) that you actually retrieved in tool outputs during this session. Never guess or fabricate an evidence_id.
4. Treat broad scope claims ("everyone", "all users", "always", "every time", "company-wide") as 'unsupported' unless get_session_stats or the session evidence proves it. A single user's HAR file can NEVER prove an issue affects "everyone".
5. Treat claims about external events not visible in a client HAR ("started after yesterday's backend deploy") as 'unverifiable' with empty evidence_ids.
6. Choose claim status by what the evidence shows:
   - 'contradicted': the evidence shows a DIFFERENT value than the claim (e.g. the claim says 500, the HAR shows 403 for that request). Cite the conflicting evidence_ids.
   - 'unsupported': the claim describes something a HAR or console log should show, but it is absent (e.g. the claim says a console error, the console log is empty; the claim says a redirect loop, no redirects appear).
   - 'unverifiable': a client HAR cannot show it either way.
   Absence of evidence is NEVER 'contradicted'.
7. Never guess a root cause or speculate. Output only observed facts with inline evidence IDs in engineer_summary (<= 600 chars).
8. List specific missing fields an engineer needs to reproduce the issue (e.g. repro_steps, order_id, browser_version) in missing_info.
9. Ensure verdict consistency:
   - If any claim is 'contradicted', verdict MUST be 'contradicted_by_evidence'.
   - Else if missing_info is non-empty, verdict MUST be 'needs_info'.
   - Else verdict MUST be 'ready_to_escalate'.
10. Write customer_reply in plain, polite language asking ONLY for the missing_info items. Never include '[REDACTED' placeholders, internal evidence IDs (R0000/C0000), or URLs in customer_reply."""


@dataclass
class PreflightRunOutcome:
    ticket_id: str
    redacted_ticket_text: str
    result: PreflightResult | None
    redaction_counts: dict[str, int]
    validation_status: str  # "passed" | "repaired" | "failed" | "budget_exceeded"
    validation_errors: list[str] = field(default_factory=list)
    cost_usd: float = 0.0
    latency_ms: float = 0.0
    tool_calls_made: int = 0
    tool_rounds_used: int = 0
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    retrieved_evidence_ids: list[str] = field(default_factory=list)
    parse_warnings: list[str] = field(default_factory=list)
    evidence_summary: list[dict[str, Any]] = field(default_factory=list)
    finish_reasons: list[str | None] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ticket_id": self.ticket_id,
            "redacted_ticket_text": self.redacted_ticket_text,
            "redaction_counts": self.redaction_counts,
            "validation_status": self.validation_status,
            "validation_errors": self.validation_errors,
            "cost_usd": round(self.cost_usd, 6),
            "latency_ms": round(self.latency_ms, 2),
            "tool_calls_made": self.tool_calls_made,
            "tool_rounds_used": self.tool_rounds_used,
            "finish_reasons": self.finish_reasons,
            "usage": {
                "prompt_tokens": self.prompt_tokens,
                "cached_tokens": self.cached_tokens,
                "completion_tokens": self.completion_tokens,
            },
            "retrieved_evidence_ids": self.retrieved_evidence_ids,
            "parse_warnings": self.parse_warnings,
            "evidence_summary": self.evidence_summary,
        }
        if self.result is not None:
            payload.update(self.result.to_dict())
        else:
            payload.update({
                "verdict": None,
                "claims": [],
                "missing_info": [],
                "engineer_summary": "",
                "customer_reply": "",
            })
        return payload


class PreflightAgent:
    def __init__(
        self,
        settings: Settings | None = None,
        ledger: SpendLedger | None = None,
        cache: ResponseCache | None = None,
        client: LLMClient | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.ledger = ledger or SpendLedger(self.settings)
        self.cache = cache or ResponseCache(self.settings)
        self.client = client or LLMClient(self.settings)

    async def _call_llm_Tracked(
        self,
        *,
        ticket_id: str,
        call_index: int,
        kind: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: str | dict[str, Any] | None,
        response_format: dict[str, Any] | None,
        max_tokens: int,
        reasoning_effort: str,
        use_cache: bool,
    ) -> tuple[LLMResponse, float]:
        cache_key = None
        if use_cache:
            cache_key = self.cache.compute_key(
                model=self.settings.model_id,
                messages=messages,
                tools=tools,
                response_format=response_format,
            )
            cached_data = self.cache.get(cache_key)
            if cached_data is not None:
                resp = LLMResponse(
                    content=cached_data.get("content"),
                    tool_calls=[],
                    prompt_tokens=int(cached_data.get("usage", {}).get("prompt_tokens", 0)),
                    cached_tokens=int(cached_data.get("usage", {}).get("cached_tokens", 0)),
                    completion_tokens=int(cached_data.get("usage", {}).get("completion_tokens", 0)),
                    latency_ms=0.2,
                    model=self.settings.model_id,
                    cached_hit=True,
                    finish_reason=cached_data.get("finish_reason", "stop"),
                )
                from app.llm_client import ToolCallSpec
                for tc in cached_data.get("tool_calls", []):
                    fn = tc.get("function", {})
                    resp.tool_calls.append(
                        ToolCallSpec(
                            id=tc.get("id", "call_0"),
                            name=fn.get("name", ""),
                            arguments=fn.get("arguments", "{}"),
                        )
                    )
                self.ledger.record_call(
                    ticket_id=ticket_id,
                    call_index=call_index,
                    kind=kind,
                    prompt_tokens=resp.prompt_tokens,
                    cached_tokens=resp.cached_tokens,
                    completion_tokens=resp.completion_tokens,
                    cost_usd=0.0,
                    latency_ms=resp.latency_ms,
                    model=self.settings.model_id,
                    messages=messages,
                    tool_calls=[tc.to_dict() for tc in resp.tool_calls],
                    response_payload=resp.content,
                    cached_hit=True,
                    reasoning_effort=reasoning_effort,
                )
                return resp, 0.0

        # Check global budget before making the request
        estimated_cost = 0.0 if self.settings.mock_llm else 0.0005
        self.ledger.assert_can_spend(estimated_cost)

        t_call = time.perf_counter()
        try:
            resp = await self.client.complete(
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
                response_format=response_format,
                max_tokens=max_tokens,
                temperature=0.0,
                reasoning_effort=reasoning_effort,
            )
        except LLMClientError as err:
            err_latency_ms = (time.perf_counter() - t_call) * 1000.0
            err_body = getattr(err, "error_body", "") or str(err)
            self.ledger.record_call(
                ticket_id=ticket_id,
                call_index=call_index,
                kind="error",
                prompt_tokens=0,
                cached_tokens=0,
                completion_tokens=0,
                cost_usd=0.0,
                latency_ms=err_latency_ms,
                model=self.settings.model_id,
                messages=messages,
                tool_calls=[],
                response_payload={
                    "status_code": err.status_code,
                    "error_body": err_body,
                },
                cached_hit=False,
                status_code=err.status_code,
                error_body=err_body,
                reasoning_effort=reasoning_effort,
            )
            raise

        call_cost = (
            0.0
            if self.settings.mock_llm
            else self.ledger.compute_cost_usd(resp.prompt_tokens, resp.completion_tokens, resp.cached_tokens)
        )
        self.ledger.record_call(
            ticket_id=ticket_id,
            call_index=call_index,
            kind=kind,
            prompt_tokens=resp.prompt_tokens,
            cached_tokens=resp.cached_tokens,
            completion_tokens=resp.completion_tokens,
            cost_usd=call_cost,
            latency_ms=resp.latency_ms,
            model=self.settings.model_id,
            messages=messages,
            tool_calls=[tc.to_dict() for tc in resp.tool_calls],
            response_payload=resp.content,
            cached_hit=False,
            reasoning_effort=reasoning_effort,
        )
        if use_cache and cache_key is not None:
            self.cache.set(cache_key, self.settings.model_id, resp.to_dict())

        return resp, call_cost

    @staticmethod
    async def _execute_tool_calls_round(
        resp: LLMResponse,
        store: EvidenceStore,
        messages: list[dict[str, Any]],
        retrieved_ids: set[str],
    ) -> int:
        messages.append({
            "role": "assistant",
            "content": resp.content or "",
            "tool_calls": [tc.to_dict() for tc in resp.tool_calls],
        })

        async def _run_one_tool(tc_id: str, name: str, args_str: str) -> tuple[str, str, set[str]]:
            out_json, ids = await asyncio.to_thread(execute_tool_call, store, name, args_str)
            return tc_id, out_json, ids

        results = await asyncio.gather(
            *[_run_one_tool(tc.id, tc.name, tc.arguments) for tc in resp.tool_calls]
        )
        for tc_id, out_json, ids in results:
            retrieved_ids.update(ids)
            messages.append({
                "role": "tool",
                "tool_call_id": tc_id,
                "content": out_json,
            })
        return len(resp.tool_calls)

    async def check_ticket(
        self,
        ticket_text: str,
        har_data: str | bytes | dict[str, Any],
        *,
        ticket_id: str = "ticket-0001",
        sidecar_console: list[dict[str, Any]] | None = None,
        use_cache: bool | None = None,
    ) -> PreflightRunOutcome:
        t_start = time.perf_counter()
        cache_enabled = self.settings.use_cache if use_cache is None else use_cache

        # 1. Deterministic redaction before anything enters EvidenceStore or model context
        redactor = TicketRedactor()
        redacted_ticket = redactor.redact_text(ticket_text)
        parsed_har = parse_har(har_data, redactor, sidecar_console=sidecar_console)
        store = EvidenceStore(
            redacted_ticket_text=redacted_ticket,
            parse_result=parsed_har,
            redaction_counts=redactor.redaction_counts,
        )

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": f"REDACTED SUPPORT TICKET:\n{redacted_ticket}",
            },
        ]

        retrieved_ids: set[str] = set()
        ticket_cost = 0.0
        total_prompt = 0
        total_cached = 0
        total_completion = 0
        tool_calls_made = 0
        tool_rounds_used = 0
        call_index = 0
        finish_reasons: list[str | None] = []

        def _budget_exceeded_outcome() -> PreflightRunOutcome:
            return PreflightRunOutcome(
                ticket_id=ticket_id,
                redacted_ticket_text=redacted_ticket,
                result=None,
                redaction_counts=redactor.redaction_counts,
                validation_status="budget_exceeded",
                validation_errors=[
                    f"Per-ticket cap of ${self.settings.per_ticket_cap_usd:.4f} exceeded (${ticket_cost:.6f})."
                ],
                cost_usd=ticket_cost,
                latency_ms=(time.perf_counter() - t_start) * 1000.0,
                tool_calls_made=tool_calls_made,
                tool_rounds_used=tool_rounds_used,
                prompt_tokens=total_prompt,
                cached_tokens=total_cached,
                completion_tokens=total_completion,
                retrieved_evidence_ids=sorted(retrieved_ids),
                parse_warnings=store.warnings,
                finish_reasons=finish_reasons,
            )

        try:
            # 2. Agentic Tool-Calling Loop (at most MAX_TOOL_ROUNDS = 6)
            while tool_rounds_used < self.settings.max_tool_rounds:
                if ticket_cost >= self.settings.per_ticket_cap_usd:
                    return _budget_exceeded_outcome()

                call_index += 1
                resp, cost = await self._call_llm_Tracked(
                    ticket_id=ticket_id,
                    call_index=call_index,
                    kind="tool_round",
                    messages=messages,
                    tools=TOOL_SCHEMAS,
                    tool_choice="auto",
                    response_format=None,
                    max_tokens=self.settings.tool_round_max_tokens,
                    reasoning_effort=self.settings.tool_round_reasoning_effort,
                    use_cache=cache_enabled,
                )
                finish_reasons.append(resp.finish_reason)
                ticket_cost += cost
                total_prompt += resp.prompt_tokens
                total_cached += resp.cached_tokens
                total_completion += resp.completion_tokens

                # If finish_reason == "length" and there are no tool_calls, the round was truncated:
                # retry that round once with double the token limit, and don't treat it as done.
                if not resp.tool_calls and resp.finish_reason in ("length", "max_tokens"):
                    if ticket_cost >= self.settings.per_ticket_cap_usd:
                        return _budget_exceeded_outcome()
                    call_index += 1
                    resp, retry_cost = await self._call_llm_Tracked(
                        ticket_id=ticket_id,
                        call_index=call_index,
                        kind="tool_round",
                        messages=messages,
                        tools=TOOL_SCHEMAS,
                        tool_choice="auto",
                        response_format=None,
                        max_tokens=self.settings.tool_round_max_tokens * 2,
                        reasoning_effort=self.settings.tool_round_reasoning_effort,
                        use_cache=cache_enabled,
                    )
                    finish_reasons.append(resp.finish_reason)
                    ticket_cost += retry_cost
                    total_prompt += resp.prompt_tokens
                    total_cached += resp.cached_tokens
                    total_completion += resp.completion_tokens

                if not resp.tool_calls:
                    break

                tool_rounds_used += 1
                tool_calls_made += await self._execute_tool_calls_round(
                    resp, store, messages, retrieved_ids
                )

            # Check per-ticket spend cap before final call
            if ticket_cost >= self.settings.per_ticket_cap_usd:
                return _budget_exceeded_outcome()

            # 3. Final structured verdict call with strict JSON schema and tool_choice="auto".
            #    If the model returns tool_calls, execute them and call again within max_tool_rounds total.
            while True:
                if ticket_cost >= self.settings.per_ticket_cap_usd:
                    return _budget_exceeded_outcome()
                call_index += 1
                final_resp, cost = await self._call_llm_Tracked(
                    ticket_id=ticket_id,
                    call_index=call_index,
                    kind="final",
                    messages=messages,
                    tools=TOOL_SCHEMAS,
                    tool_choice="auto",
                    response_format=PreflightResult.response_format_payload(),
                    max_tokens=self.settings.final_call_max_tokens,
                    reasoning_effort=self.settings.final_reasoning_effort,
                    use_cache=cache_enabled,
                )
                finish_reasons.append(final_resp.finish_reason)
                ticket_cost += cost
                total_prompt += final_resp.prompt_tokens
                total_cached += final_resp.cached_tokens
                total_completion += final_resp.completion_tokens

                if final_resp.tool_calls and tool_rounds_used < self.settings.max_tool_rounds:
                    tool_rounds_used += 1
                    tool_calls_made += await self._execute_tool_calls_round(
                        final_resp, store, messages, retrieved_ids
                    )
                    continue
                break

            was_truncated = final_resp.finish_reason in ("length", "max_tokens")
            result, val_report = self._parse_and_validate(final_resp.content, store, retrieved_ids)
            if was_truncated and not val_report.passed:
                val_report.errors.insert(
                    0,
                    f"Response was truncated (finish_reason={final_resp.finish_reason}). Keep reasoning concise so the full JSON fits.",
                )
            validation_status = "passed" if val_report.passed else "failed"

            # 4. Single Repair Attempt if validation fails or response was truncated
            if not val_report.passed:
                repair_max_tokens = (
                    max(self.settings.final_call_max_tokens * 2, 2400)
                    if was_truncated
                    else self.settings.final_call_max_tokens
                )
                repair_prompt = (
                    "Your structured PreflightResult failed deterministic citation/quote validation with the following errors:\n"
                    + "\n".join(f"- {e}" for e in val_report.errors)
                    + "\n\nFix all errors immediately. Only cite evidence_ids from this retrieved set: "
                    + json.dumps(sorted(retrieved_ids))
                    + ". Ensure every claim.quote is an exact verbatim substring of the redacted ticket text."
                )
                messages.append({"role": "assistant", "content": final_resp.content or "{}"})
                messages.append({"role": "user", "content": repair_prompt})

                while True:
                    if ticket_cost >= self.settings.per_ticket_cap_usd:
                        return _budget_exceeded_outcome()
                    call_index += 1
                    repair_resp, r_cost = await self._call_llm_Tracked(
                        ticket_id=ticket_id,
                        call_index=call_index,
                        kind="repair",
                        messages=messages,
                        tools=TOOL_SCHEMAS,
                        tool_choice="auto",
                        response_format=PreflightResult.response_format_payload(),
                        max_tokens=repair_max_tokens,
                        reasoning_effort=self.settings.final_reasoning_effort,
                        use_cache=cache_enabled,
                    )
                    finish_reasons.append(repair_resp.finish_reason)
                    ticket_cost += r_cost
                    total_prompt += repair_resp.prompt_tokens
                    total_cached += repair_resp.cached_tokens
                    total_completion += repair_resp.completion_tokens

                    if repair_resp.tool_calls and tool_rounds_used < self.settings.max_tool_rounds:
                        tool_rounds_used += 1
                        tool_calls_made += await self._execute_tool_calls_round(
                            repair_resp, store, messages, retrieved_ids
                        )
                        continue
                    break

                repaired_result, repaired_report = self._parse_and_validate(
                    repair_resp.content, store, retrieved_ids
                )
                if repaired_result is not None:
                    result = repaired_result
                val_report = repaired_report
                validation_status = "repaired" if repaired_report.passed else "failed"

            evidence_summary = [e.to_dict() for e in store.all_events_sorted()]
            return PreflightRunOutcome(
                ticket_id=ticket_id,
                redacted_ticket_text=redacted_ticket,
                result=result,
                redaction_counts=redactor.redaction_counts,
                validation_status=validation_status,
                validation_errors=val_report.errors,
                cost_usd=ticket_cost,
                latency_ms=(time.perf_counter() - t_start) * 1000.0,
                tool_calls_made=tool_calls_made,
                tool_rounds_used=tool_rounds_used,
                prompt_tokens=total_prompt,
                cached_tokens=total_cached,
                completion_tokens=total_completion,
                retrieved_evidence_ids=sorted(retrieved_ids),
                parse_warnings=store.warnings,
                evidence_summary=evidence_summary,
                finish_reasons=finish_reasons,
            )

        except BudgetExhausted as exc:
            return PreflightRunOutcome(
                ticket_id=ticket_id,
                redacted_ticket_text=redacted_ticket,
                result=None,
                redaction_counts=redactor.redaction_counts,
                validation_status="budget_exceeded",
                validation_errors=[str(exc)],
                cost_usd=ticket_cost,
                latency_ms=(time.perf_counter() - t_start) * 1000.0,
                tool_calls_made=tool_calls_made,
                tool_rounds_used=tool_rounds_used,
                prompt_tokens=total_prompt,
                cached_tokens=total_cached,
                completion_tokens=total_completion,
                retrieved_evidence_ids=sorted(retrieved_ids),
                parse_warnings=store.warnings,
                finish_reasons=finish_reasons,
            )
        except Exception as exc:
            return PreflightRunOutcome(
                ticket_id=ticket_id,
                redacted_ticket_text=redacted_ticket,
                result=None,
                redaction_counts=redactor.redaction_counts,
                validation_status="failed",
                validation_errors=[f"Agent execution error: {exc}"],
                cost_usd=ticket_cost,
                latency_ms=(time.perf_counter() - t_start) * 1000.0,
                tool_calls_made=tool_calls_made,
                tool_rounds_used=tool_rounds_used,
                prompt_tokens=total_prompt,
                cached_tokens=total_cached,
                completion_tokens=total_completion,
                retrieved_evidence_ids=sorted(retrieved_ids),
                parse_warnings=store.warnings,
                finish_reasons=finish_reasons,
            )

    @staticmethod
    def _parse_and_validate(
        raw_content: str | None,
        store: EvidenceStore,
        retrieved_ids: set[str],
    ) -> tuple[PreflightResult | None, ValidationReport]:
        if not raw_content:
            return None, ValidationReport(passed=False, errors=["Empty response content from model."])
        try:
            data = json.loads(raw_content)
            result = PreflightResult.from_dict(data)
        except Exception as exc:
            return None, ValidationReport(passed=False, errors=[f"Schema parse failure: {exc}"])

        report = validate_preflight_result(result, store, retrieved_ids)
        return result, report
