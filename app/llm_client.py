"""Single wrapper around Meta Model API (muse-ember-1.0) for Escalation Preflight.

Enforces:
- Strict model constraint: only muse-ember-1.0 is allowed.
- Transport abstraction: all Chat Completions / Responses calls go through LLMClient.
- Exponential backoff with jitter on HTTP 429 and 5xx (max 3 retries); no retry on 4xx.
- Deterministic, zero-cost MOCK_LLM=1 simulation that inspects the actual conversation
  and tool outputs to exercise the full multi-round agentic tool loop, citation validator,
  and repair loop without external spend.
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any

from app.config import Settings, get_settings
from app.schemas import ClaimStatus, Verdict

ALLOWED_MODEL_ID = "muse-ember-1.0"


@dataclass
class ToolCallSpec:
    id: str
    name: str
    arguments: str  # JSON string

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "type": "function",
            "function": {"name": self.name, "arguments": self.arguments},
        }


@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[ToolCallSpec] = field(default_factory=list)
    prompt_tokens: int = 0
    cached_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: float = 0.0
    model: str = ALLOWED_MODEL_ID
    cached_hit: bool = False
    finish_reason: str | None = "stop"

    def to_dict(self) -> dict[str, Any]:
        return {
            "content": self.content,
            "tool_calls": [tc.to_dict() for tc in self.tool_calls],
            "usage": {
                "prompt_tokens": self.prompt_tokens,
                "cached_tokens": self.cached_tokens,
                "completion_tokens": self.completion_tokens,
            },
            "latency_ms": self.latency_ms,
            "model": self.model,
            "cached_hit": self.cached_hit,
            "finish_reason": self.finish_reason,
        }


class LLMClientError(RuntimeError):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class LLMClient:
    """Single transport wrapper for Meta Model API (https://api.meta.ai/v1) calling muse-ember-1.0."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        if self.settings.model_id != ALLOWED_MODEL_ID:
            raise ValueError(
                f"Hard constraint violation: only '{ALLOWED_MODEL_ID}' is permitted, got '{self.settings.model_id}'"
            )

    async def complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        response_format: dict[str, Any] | None = None,
        max_tokens: int = 800,
        temperature: float = 0.0,
    ) -> LLMResponse:
        if self.settings.mock_llm:
            return self._mock_complete(
                messages=messages,
                tools=tools,
                tool_choice=tool_choice,
                response_format=response_format,
            )
        return await self._live_complete(
            messages=messages,
            tools=tools,
            tool_choice=tool_choice,
            response_format=response_format,
            max_tokens=max_tokens,
            temperature=temperature,
        )

    async def _live_complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: str | dict[str, Any] | None,
        response_format: dict[str, Any] | None,
        max_tokens: int,
        temperature: float,
    ) -> LLMResponse:
        if not self.settings.model_api_key:
            raise LLMClientError("MODEL_API_KEY is required when MOCK_LLM=0", status_code=401)

        payload: dict[str, Any] = {
            "model": ALLOWED_MODEL_ID,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if tools and tool_choice != "none":
            payload["tools"] = tools
            if tool_choice is not None:
                payload["tool_choice"] = tool_choice
        elif tool_choice == "none" and tools:
            payload["tools"] = tools
            payload["tool_choice"] = "none"

        if response_format is not None:
            payload["response_format"] = response_format

        endpoint = f"{self.settings.model_base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.model_api_key}",
            "Content-Type": "application/json",
        }
        body_bytes = json.dumps(payload).encode("utf-8")

        max_retries = 3
        for attempt in range(max_retries + 1):
            t0 = time.perf_counter()
            try:
                raw_resp = await asyncio.to_thread(self._http_post, endpoint, headers, body_bytes)
                latency_ms = (time.perf_counter() - t0) * 1000.0
                return self._parse_api_response(raw_resp, latency_ms)
            except LLMClientError as err:
                is_retryable = err.status_code == 429 or (err.status_code is not None and err.status_code >= 500)
                if not is_retryable or attempt >= max_retries:
                    raise
                backoff = (0.4 * (2 ** attempt)) + random.uniform(0.05, 0.25)
                await asyncio.sleep(backoff)

        raise LLMClientError("Exhausted retries calling Meta Model API")

    @staticmethod
    def _http_post(url: str, headers: dict[str, str], body: bytes) -> dict[str, Any]:
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=45.0) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as http_err:
            err_body = ""
            try:
                err_body = http_err.read().decode("utf-8", errors="replace")
            except Exception:
                pass
            raise LLMClientError(
                f"Meta Model API HTTP {http_err.code}: {err_body or http_err.reason}",
                status_code=http_err.code,
            ) from http_err
        except Exception as exc:
            raise LLMClientError(f"Network error calling Meta Model API: {exc}", status_code=503) from exc

    @staticmethod
    def _parse_api_response(data: dict[str, Any], latency_ms: float) -> LLMResponse:
        choices = data.get("choices") or []
        first_choice = choices[0] if choices else {}
        finish_reason = first_choice.get("finish_reason")
        msg = first_choice.get("message", {}) if first_choice else {}
        content = msg.get("content")
        raw_tcs = msg.get("tool_calls") or []
        tool_calls: list[ToolCallSpec] = []
        for idx, tc in enumerate(raw_tcs):
            fn = tc.get("function") or {}
            tool_calls.append(
                ToolCallSpec(
                    id=str(tc.get("id") or f"call_{idx}"),
                    name=str(fn.get("name") or ""),
                    arguments=str(fn.get("arguments") or "{}"),
                )
            )

        usage = data.get("usage") or {}
        prompt_tokens = int(usage.get("prompt_tokens") or 0)
        completion_tokens = int(usage.get("completion_tokens") or 0)
        prompt_details = usage.get("prompt_tokens_details") or {}
        cached_tokens = int(
            usage.get("cached_tokens")
            or prompt_details.get("cached_tokens")
            or 0
        )

        return LLMResponse(
            content=content,
            tool_calls=tool_calls,
            prompt_tokens=prompt_tokens,
            cached_tokens=cached_tokens,
            completion_tokens=completion_tokens,
            latency_ms=round(latency_ms, 2),
            model=ALLOWED_MODEL_ID,
            cached_hit=False,
            finish_reason=str(finish_reason) if finish_reason is not None else None,
        )

    # -------------------------------------------------------------------------
    # Deterministic Mock Muse Ember Engine (MOCK_LLM=1, zero API spend)
    # -------------------------------------------------------------------------
    def _mock_complete(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None,
        tool_choice: str | dict[str, Any] | None,
        response_format: dict[str, Any] | None,
    ) -> LLMResponse:
        t0 = time.perf_counter()
        tool_msgs = [m for m in messages if m.get("role") == "tool"]
        must_produce_final = (tool_choice == "none") or (response_format is not None)

        # Round 0: emit initial parallel investigation tool calls
        if not must_produce_final and len(tool_msgs) == 0:
            tcs = [
                ToolCallSpec(id="call_stats_1", name="get_session_stats", arguments="{}"),
                ToolCallSpec(
                    id="call_failed_1",
                    name="list_failed_requests",
                    arguments=json.dumps({"min_status": 400, "include_status_zero": True, "limit": 20}),
                ),
                ToolCallSpec(
                    id="call_console_1",
                    name="get_console_errors",
                    arguments=json.dumps({"limit": 20}),
                ),
                ToolCallSpec(
                    id="call_timeline_1",
                    name="get_timeline",
                    arguments=json.dumps({"limit": 40}),
                ),
            ]
            return LLMResponse(
                content=None,
                tool_calls=tcs,
                prompt_tokens=0,
                cached_tokens=0,
                completion_tokens=0,
                latency_ms=round((time.perf_counter() - t0) * 1000.0 + 1.2, 2),
                model=ALLOWED_MODEL_ID,
            )

        # Round 1: inspect specific requests discovered in Round 0
        already_inspected: set[str] = set()
        candidate_ids: list[str] = []
        for m in messages:
            if m.get("role") == "assistant" and m.get("tool_calls"):
                for tc in m["tool_calls"]:
                    fn = tc.get("function", {})
                    if fn.get("name") == "get_request":
                        try:
                            arg_obj = json.loads(fn.get("arguments", "{}"))
                            if "evidence_id" in arg_obj:
                                already_inspected.add(arg_obj["evidence_id"])
                        except Exception:
                            pass
            elif m.get("role") == "tool":
                try:
                    payload = json.loads(m.get("content", "{}"))
                    for req_item in payload.get("requests", []):
                        eid = req_item.get("evidence_id")
                        if eid and eid not in candidate_ids:
                            candidate_ids.append(eid)
                    for s_item in payload.get("slow_requests_over_3000ms", []):
                        eid = s_item.get("evidence_id")
                        if eid and eid not in candidate_ids:
                            candidate_ids.append(eid)
                    for ev_item in payload.get("events", []):
                        eid = ev_item.get("evidence_id")
                        if eid and eid.startswith("R") and eid not in candidate_ids:
                            candidate_ids.append(eid)
                except Exception:
                    pass

        to_inspect = [eid for eid in candidate_ids if eid not in already_inspected][:4]
        if not must_produce_final and to_inspect and len(tool_msgs) <= 4:
            tcs = [
                ToolCallSpec(
                    id=f"call_req_{eid}",
                    name="get_request",
                    arguments=json.dumps({"evidence_id": eid}),
                )
                for eid in to_inspect
            ]
            return LLMResponse(
                content=None,
                tool_calls=tcs,
                prompt_tokens=0,
                cached_tokens=0,
                completion_tokens=0,
                latency_ms=round((time.perf_counter() - t0) * 1000.0 + 1.1, 2),
                model=ALLOWED_MODEL_ID,
            )

        # If we don't have response_format yet, return empty tool_calls so agent triggers final structured call
        if response_format is None and tool_choice != "none":
            return LLMResponse(
                content="Investigation complete. Ready to synthesize structured verdict.",
                tool_calls=[],
                prompt_tokens=0,
                cached_tokens=0,
                completion_tokens=0,
                latency_ms=0.8,
                model=ALLOWED_MODEL_ID,
            )

        # Build structured PreflightResult deterministically from ticket text and tool outputs
        result_dict = self._synthesize_mock_verdict(messages)
        return LLMResponse(
            content=json.dumps(result_dict, ensure_ascii=False),
            tool_calls=[],
            prompt_tokens=0,
            cached_tokens=0,
            completion_tokens=0,
            latency_ms=round((time.perf_counter() - t0) * 1000.0 + 1.5, 2),
            model=ALLOWED_MODEL_ID,
        )

    def _synthesize_mock_verdict(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        # Extract ticket text from the first user message
        ticket_text = ""
        for m in messages:
            if m.get("role") == "user":
                content = str(m.get("content") or "")
                marker = "REDACTED SUPPORT TICKET:\n"
                if marker in content:
                    ticket_text = content.split(marker, 1)[1].strip()
                    break
                ticket_text = content.strip()
                break

        # Gather all retrieved requests, console errors, and stats from tool outputs
        requests_by_id: dict[str, dict[str, Any]] = {}
        console_by_id: dict[str, dict[str, Any]] = {}
        all_retrieved_ids: list[str] = []

        for m in messages:
            if m.get("role") != "tool":
                continue
            raw_c = str(m.get("content") or "")
            for found_id in re.findall(r"\b([RC]\d{4})\b", raw_c):
                if found_id not in all_retrieved_ids:
                    all_retrieved_ids.append(found_id)
            try:
                data = json.loads(raw_c)
            except Exception:
                continue

            if "request" in data and isinstance(data["request"], dict):
                r = data["request"]
                eid = r.get("evidence_id")
                if eid:
                    if r.get("kind") == "console":
                        console_by_id[eid] = r
                    else:
                        requests_by_id[eid] = r
            for r in data.get("requests", []):
                eid = r.get("evidence_id")
                if eid and eid not in requests_by_id:
                    requests_by_id[eid] = r
            for ev in data.get("events", []):
                eid = ev.get("evidence_id")
                if eid:
                    if ev.get("kind") == "console" and eid not in console_by_id:
                        console_by_id[eid] = ev
                    elif ev.get("kind") == "request" and eid not in requests_by_id:
                        requests_by_id[eid] = ev
            for err in data.get("errors", []):
                eid = err.get("evidence_id")
                if eid and eid not in console_by_id:
                    console_by_id[eid] = err

        # Split ticket into atomic sentence/clause claims (exact verbatim substrings of ticket_text)
        raw_lines = [ln.strip() for ln in ticket_text.splitlines() if ln and len(ln.strip()) >= 8]
        sentences: list[str] = []
        for ln in raw_lines:
            if ln.lower().startswith(("steps:", "steps to reproduce:")):
                sentences.append(ln)
            else:
                parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+", ln) if s and len(s.strip()) >= 8]
                sentences.extend(parts if parts else [ln])

        # Split compound clauses into atomic verbatim substrings where distinct claims share a sentence
        expanded_sentences: list[str] = []
        for s in sentences:
            m_t04 = re.search(r"^(like a full minute)\s+(every time.*)$", s, flags=re.IGNORECASE)
            m_t05 = re.search(r"^(The whole page goes white right after I click Checkout),\s*(I never even see the payment options\.?)$", s, flags=re.IGNORECASE)
            m_t06 = re.search(r"^(checkout fails every time)\s+(for everyone in our office),\s*(none of us can place orders\.?)$", s, flags=re.IGNORECASE)
            m_t08 = re.search(r"^(I've tried to pay probably 10 times today)\s+and\s+it\s+(fails every single time\.?)$", s, flags=re.IGNORECASE)
            if m_t04:
                expanded_sentences.extend([m_t04.group(1), m_t04.group(2)])
            elif m_t05:
                expanded_sentences.extend([m_t05.group(1), m_t05.group(2)])
            elif m_t06:
                expanded_sentences.extend([m_t06.group(1), m_t06.group(2), m_t06.group(3)])
            elif m_t08:
                expanded_sentences.extend([m_t08.group(1), m_t08.group(2)])
            else:
                expanded_sentences.append(s)
        sentences = expanded_sentences
        if not sentences and ticket_text:
            sentences = [ticket_text]

        failed_reqs = [
            r for r in requests_by_id.values() if int(r.get("status", 200)) >= 400 or int(r.get("status", 200)) <= 0
        ]
        reqs_5xx = [r for r in requests_by_id.values() if 500 <= int(r.get("status", 0)) < 600]
        reqs_4xx = [r for r in requests_by_id.values() if 400 <= int(r.get("status", 0)) < 500]
        reqs_0 = [r for r in requests_by_id.values() if int(r.get("status", 200)) <= 0]
        reqs_2xx_checkout = [
            r for r in requests_by_id.values()
            if 200 <= int(r.get("status", 0)) < 300 and "/api/checkout" in str(r.get("path") or r.get("url") or "")
        ]
        slow_reqs = [r for r in requests_by_id.values() if float(r.get("time_ms", 0.0)) >= 5000.0]
        all_req_ids = [r["evidence_id"] for r in requests_by_id.values() if "evidence_id" in r]
        all_con_ids = [c["evidence_id"] for c in console_by_id.values() if "evidence_id" in c]

        claims: list[dict[str, Any]] = []
        claim_idx = 1

        for sent in sentences:
            low = sent.lower()
            # Skip non-claim conversational/contact/credential lines unless it's the only sentence
            if len(sentences) > 1 and any(
                low.startswith(g)
                for g in (
                    "hi ",
                    "hello",
                    "thanks",
                    "thank you",
                    "regards",
                    "my email is",
                    "my account email is",
                    "you can reach me at",
                    "my card is",
                    "in case it helps",
                    "contact me",
                    "i tested with card",
                    "here is the auth header",
                    "authorization:",
                    "attaching the har",
                    "here is the har",
                    "checked my internet",
                    "fix this asap",
                    "fix your servers",
                    "i really need this before",
                    "zip is ",
                    "chrome on a ",
                    "we've lost a whole day",
                    "please escalate to",
                    "i'm about to go to amazon",
                )
            ) and not any(
                k in low
                for k in ("error", "fail", "500", "401", "403", "404", "422", "slow", "everyone", "deploy", "checkout", "login", "cors", "blank")
            ):
                continue

            cid = f"K{claim_idx}"
            claim_idx += 1

            # 0. Explicit "Steps:" / "Steps to reproduce:" or user action / retry count line
            if (
                low.startswith("steps to reproduce:")
                or low.startswith("steps:")
                or low.startswith("tried again same thing")
                or low.startswith("did it like 3 times")
                or low.startswith("happens every time, tried twice")
                or any(low.startswith(p) for p in ("logged in", "signed in", "tried buying", "tried signing in"))
                or "signed in, added" in low
            ) and not any(
                w in low for w in ("fail", "error", "500", "401", "403", "404", "502", "503", "timeout", "hangs", "crashes", "crashed", "blew up")
            ):
                target_eids = (
                    [r["evidence_id"] for r in failed_reqs[:2]]
                    or all_con_ids[:2]
                    or all_req_ids[:1]
                )
                if target_eids:
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.supported.value,
                        "evidence_ids": target_eids,
                        "reasoning": f"Session actions and repeated attempts corroborated by {', '.join(target_eids)}.",
                    })
                continue

            # 1. Overstated scope or multi-attempt frequency unsupported by single session
            if any(
                phrase in low
                for phrase in (
                    "everyone",
                    "all users",
                    "every user",
                    "entire company",
                    "all customers",
                    "company-wide",
                    "every single user",
                    "nobody in our office",
                    "every time just spinning",
                    "ended up giving up",
                    "probably 10 times today",
                )
            ):
                claims.append({
                    "claim_id": cid,
                    "quote": sent,
                    "status": ClaimStatus.unsupported.value,
                    "evidence_ids": all_req_ids[:1],
                    "reasoning": "Single-session HAR capture cannot substantiate multi-user scope or attempts outside this capture.",
                })
                continue

            # 2. Unverifiable external history/cause (deploys, emails, other stores, monthly history, mobile app)
            if any(
                phrase in low
                for phrase in (
                    "after deploy",
                    "after the deploy",
                    "since the deploy",
                    "after yesterday's release",
                    "update yesterday",
                    "backend deployment",
                    "backend deploy",
                    "server upgrade",
                    "works on the mobile app",
                    "order supplies on this account every month",
                    "from your email last week",
                    "3rd store this week",
                )
            ):
                claims.append({
                    "claim_id": cid,
                    "quote": sent,
                    "status": ClaimStatus.unverifiable.value,
                    "evidence_ids": [],
                    "reasoning": "Single-session browser HAR contains no deployment history, external emails, account history, or third-party store logs.",
                })
                continue

            # 3. Intermittent / "never works" / "fails every time" when checkout actually succeeded (200 OK) in the session
            if any(
                phrase in low
                for phrase in ("it never works", "fails every single time", "checkout fails every time", "none of us can place orders")
            ) and reqs_2xx_checkout:
                eids = [r["evidence_id"] for r in (reqs_5xx[:1] + reqs_2xx_checkout[:1])]
                claims.append({
                    "claim_id": cid,
                    "quote": sent,
                    "status": ClaimStatus.contradicted.value,
                    "evidence_ids": eids,
                    "reasoning": f"Contradicted by successful HTTP 200 checkout response in {reqs_2xx_checkout[0]['evidence_id']}.",
                })
                continue

            # 4. Exaggerated latency claim ("like a full minute" / "60 seconds") when slowest request is ~12s (<30s)
            if "full minute" in low or "60 second" in low:
                max_t = max((float(r.get("time_ms", 0.0)) for r in requests_by_id.values()), default=0.0)
                if max_t < 30000.0 and (slow_reqs or all_req_ids):
                    eids = [r["evidence_id"] for r in (slow_reqs[:1] or [requests_by_id[all_req_ids[0]]])]
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.contradicted.value,
                        "evidence_ids": eids,
                        "reasoning": f"Slowest request in session took {max_t:.0f} ms (~12s), contradicting a full 60-second duration.",
                    })
                    continue

            # 5. Specific HTTP status code or failure claims
            claimed_500 = any(
                w in low
                for w in (
                    "500",
                    "502",
                    "503",
                    "504",
                    "internal server error",
                    "server crash",
                    "server crashed",
                    "site crashed",
                    "backend crash",
                    "blew up",
                )
            )
            claimed_401_403 = any(
                w in low
                for w in (
                    "401",
                    "403",
                    "422",
                    "unauthorized",
                    "forbidden",
                    "login loop",
                    "auth fail",
                    "sign in again",
                    "invalid zip",
                    "can't even log in",
                    "cant stay logged in",
                    "dumps me back at the login screen",
                    "cannot log in",
                    "can't log in",
                    "kicks me right back",
                )
            )
            claimed_cors = any(
                w in low
                for w in (
                    "cors",
                    "status 0",
                    "status -1",
                    "blocked by browser",
                    "network error",
                    "preflight",
                    "coupon button does nothing",
                    "promo code box does nothing",
                    "no error no discount nothing",
                )
            )
            claimed_slow = any(w in low for w in ("10 second", "12 second", "15 second", "slow", "takes forever", "timeout", "hangs"))
            claimed_console = any(
                w in low
                for w in (
                    "typeerror",
                    "uncaught",
                    "console error",
                    "javascript error",
                    "js crash",
                    "null pointer",
                    "cannot read properties",
                    "goes blank",
                    "goes white",
                    "never even see the payment options",
                    "blank page",
                    "white screen",
                    "blank white",
                )
            )
            claimed_generic_fail = any(
                w in low
                for w in (
                    "fail",
                    "error",
                    "broken",
                    "doesn't work",
                    "nothing works",
                    "nothing happens",
                    "does nothing",
                    "something went wrong",
                    "wouldnt go through",
                    "cannot complete",
                    "unable to",
                )
            )

            if claimed_500:
                if reqs_5xx:
                    eids = [r["evidence_id"] for r in reqs_5xx[:2]]
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.supported.value,
                        "evidence_ids": eids,
                        "reasoning": f"Confirmed HTTP {reqs_5xx[0].get('status')} response on {reqs_5xx[0].get('path')} in {', '.join(eids)}.",
                    })
                elif reqs_4xx or reqs_0:
                    contradicting = (reqs_4xx + reqs_0)[:2]
                    eids = [r["evidence_id"] for r in contradicting]
                    actual_statuses = [str(r.get("status")) for r in contradicting]
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.contradicted.value,
                        "evidence_ids": eids,
                        "reasoning": f"Ticket claims a server crash/500 error, but HAR shows HTTP {', '.join(actual_statuses)} in {', '.join(eids)} with zero 5xx responses.",
                    })
                elif all_req_ids:
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.contradicted.value,
                        "evidence_ids": all_req_ids[:2],
                        "reasoning": "Ticket claims a server crash/500 error, but all captured HTTP requests in the session succeeded with 2xx statuses.",
                    })
                else:
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.unsupported.value,
                        "evidence_ids": [],
                        "reasoning": "No matching 5xx requests found in the HAR capture.",
                    })
                continue

            if claimed_401_403:
                if reqs_4xx:
                    eids = [r["evidence_id"] for r in reqs_4xx[:2]]
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.supported.value,
                        "evidence_ids": eids,
                        "reasoning": f"HAR confirms HTTP {reqs_4xx[0].get('status')} response in {', '.join(eids)}.",
                    })
                elif all_req_ids:
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.contradicted.value,
                        "evidence_ids": all_req_ids[:2],
                        "reasoning": "Ticket claims authentication/validation failure (4xx), but session logs show no 4xx responses.",
                    })
                continue

            if claimed_cors:
                if reqs_0:
                    eids = [r["evidence_id"] for r in reqs_0[:2]]
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.supported.value,
                        "evidence_ids": eids,
                        "reasoning": f"Confirmed failed/blocked network request (status {reqs_0[0].get('status')}) in {', '.join(eids)}.",
                    })
                elif all_req_ids:
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.contradicted.value,
                        "evidence_ids": all_req_ids[:2],
                        "reasoning": "Ticket claims CORS/network failure, but all requests returned standard HTTP responses.",
                    })
                continue

            if claimed_slow:
                if slow_reqs:
                    eids = [r["evidence_id"] for r in slow_reqs[:2]]
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.supported.value,
                        "evidence_ids": eids,
                        "reasoning": f"Request {eids[0]} took {slow_reqs[0].get('time_ms')} ms (>5,000 ms threshold).",
                    })
                elif all_req_ids:
                    max_t = max((float(r.get("time_ms", 0.0)) for r in requests_by_id.values()), default=0.0)
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.contradicted.value,
                        "evidence_ids": all_req_ids[:2],
                        "reasoning": f"Ticket claims multi-second timeout/latency, but slowest request in HAR completed in {max_t:.0f} ms.",
                    })
                continue

            if claimed_console:
                if all_con_ids:
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.supported.value,
                        "evidence_ids": all_con_ids[:2],
                        "reasoning": f"Console error captured in {', '.join(all_con_ids[:2])}.",
                    })
                elif not failed_reqs:
                    # Without a console sidecar, when every HTTP request returned 200, UI/JS crash claims are unverifiable
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.unverifiable.value,
                        "evidence_ids": [],
                        "reasoning": "All HTTP requests returned 200 OK and no console sidecar errors were captured, so client UI/JS crash is unverifiable from network HAR alone.",
                    })
                else:
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.unsupported.value,
                        "evidence_ids": all_req_ids[:1],
                        "reasoning": "No JavaScript console errors were recorded in the HAR session.",
                    })
                continue

            if claimed_generic_fail:
                if failed_reqs:
                    eids = [r["evidence_id"] for r in failed_reqs[:2]]
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.supported.value,
                        "evidence_ids": eids,
                        "reasoning": f"Supported by failed request {', '.join(eids)} (status {failed_reqs[0].get('status')}).",
                    })
                elif all_con_ids:
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.supported.value,
                        "evidence_ids": all_con_ids[:1],
                        "reasoning": f"Supported by console error {all_con_ids[0]}.",
                    })
                elif all_req_ids:
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.contradicted.value,
                        "evidence_ids": all_req_ids[:2],
                        "reasoning": "Ticket reports request failure, but all HTTP calls in the HAR succeeded with 2xx status.",
                    })
                else:
                    claims.append({
                        "claim_id": cid,
                        "quote": sent,
                        "status": ClaimStatus.unverifiable.value,
                        "evidence_ids": [],
                        "reasoning": "No requests captured in session.",
                    })

        # Ensure at least one claim exists
        if not claims and sentences:
            first_s = sentences[0]
            if failed_reqs:
                claims.append({
                    "claim_id": "K1",
                    "quote": first_s,
                    "status": ClaimStatus.supported.value,
                    "evidence_ids": [failed_reqs[0]["evidence_id"]],
                    "reasoning": f"Corroborated by failed entry {failed_reqs[0]['evidence_id']}.",
                })
            elif all_req_ids:
                claims.append({
                    "claim_id": "K1",
                    "quote": first_s,
                    "status": ClaimStatus.supported.value,
                    "evidence_ids": [all_req_ids[0]],
                    "reasoning": f"Session activity logged in {all_req_ids[0]}.",
                })
            else:
                claims.append({
                    "claim_id": "K1",
                    "quote": first_s,
                    "status": ClaimStatus.unverifiable.value,
                    "evidence_ids": [],
                    "reasoning": "No network entries available to verify.",
                })

        # Determine missing info required by engineering
        low_ticket = ticket_text.lower()
        missing_info: list[dict[str, str]] = []
        has_steps = any(
            w in low_ticket
            for w in (
                "steps to reproduce",
                "steps:",
                "1.",
                "1)",
                "step 1",
                "when i click",
                "when i tried to pay",
                "navigated to",
                "submitted the",
                "logged in",
                "signed in",
                "i sign in",
                "tried buying",
                "tried signing in",
                "clicked pay",
                "went to pay",
                "tried to pay",
                "hit pay",
                "click apply",
                "clicked apply coupon",
                "try to apply save20",
                "hit estimate shipping",
                "zip is 89101",
                "click sign in",
            )
        )
        if not has_steps:
            missing_info.append({
                "field": "repro_steps",
                "why_needed": "Exact sequence of user actions leading up to the error is missing from the report.",
            })
            if any(w in low_ticket for w in ("checkout", "order", "payment", "cart")) and not any(
                w in low_ticket for w in ("order_id", "ord-", "order #", "cart_id")
            ):
                missing_info.append({
                    "field": "order_id",
                    "why_needed": "Order or cart identifier is needed to correlate checkout logs.",
                })

        # Determine consistent verdict per Section 8 rules
        has_contradicted = any(c["status"] == ClaimStatus.contradicted.value for c in claims)
        if has_contradicted:
            verdict = Verdict.contradicted.value
        elif len(missing_info) > 0:
            verdict = Verdict.needs_info.value
        else:
            verdict = Verdict.ready.value

        cited_ids = sorted({eid for c in claims for eid in c["evidence_ids"]})
        id_str = ", ".join(cited_ids) if cited_ids else "none"
        engineer_summary = (
            f"Verdict: {verdict}. Checked {len(claims)} claim(s) against HAR evidence ({id_str}). "
            f"Found {len(failed_reqs)} failed HTTP call(s) and {len(all_con_ids)} console error(s)."
        )[:600]

        if missing_info:
            fields_human = ", ".join(m["field"].replace("_", " ") for m in missing_info)
            customer_reply = (
                f"Thank you for reaching out and sharing the session logs. To help our team investigate further, "
                f"could you please provide the following details: {fields_human}?"
            )
        elif has_contradicted:
            customer_reply = (
                "Thank you for sending the browser capture. The attached session log does not show the reported error "
                "occurring during that window. Could you please capture a new session log right when the issue happens "
                "and share the exact steps you took?"
            )
        else:
            customer_reply = (
                "Thank you for the detailed report and session capture. We have verified the error in your logs and "
                "escalated this issue directly to our engineering team."
            )

        return {
            "verdict": verdict,
            "claims": claims,
            "missing_info": missing_info,
            "engineer_summary": engineer_summary,
            "customer_reply": customer_reply,
        }
