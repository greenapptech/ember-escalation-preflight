"""Comprehensive unit test suite for Escalation Preflight (runs with MOCK_LLM=1, zero API spend).

Covers all Section 13 required test scenarios:
1. Parser: malformed entries, base64 bodies, status-0 entries, sidecar console
2. Redactor: every detector (Authorization, Cookie, Set-Cookie, JWT, Bearer, AWS key,
   generic key-value, Email, US phone, Luhn true/false cards), placeholder consistency,
   no secret leaking into tool output
3. Tools: argument validation, truncation (>1,500 tokens / 5,500 chars), unknown IDs
4. Validator: fabricated ID, unretrieved ID, non-substring quote, inconsistent verdict,
   leaked placeholder/URL/evidence ID in customer reply
5. Ledger: persistence across restarts, hard stop at threshold ($9.00), long-context (>200K) tier
6. Agent: mocked tool-call loop with parallel calls, max-rounds cutoff, repair path
"""
from __future__ import annotations

import asyncio
import base64
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from app.agent import PreflightAgent
from app.cache import ResponseCache
from app.config import Settings
from app.evidence_store import EvidenceStore
from app.har_parser import parse_har
from app.ledger import BudgetExhausted, SpendLedger
from app.llm_client import LLMClient, LLMResponse, ToolCallSpec
from app.redactor import TicketRedactor, is_luhn_valid
from app.schemas import Claim, ClaimStatus, MissingInfo, PreflightResult, Verdict
from app.tools import execute_tool_call
from app.validator import validate_preflight_result


class TestRedactor(unittest.TestCase):
    def test_luhn_validation_true_and_false(self) -> None:
        # Valid Luhn test numbers
        self.assertTrue(is_luhn_valid("4242424242424242"))
        self.assertTrue(is_luhn_valid("4242 4242 4242 4242"))
        self.assertTrue(is_luhn_valid("5425-2334-3010-9903"))
        # Invalid Luhn checksum (last digit altered)
        self.assertFalse(is_luhn_valid("4242424242424243"))
        # Too short / non-card timestamps
        self.assertFalse(is_luhn_valid("1732549200"))
        self.assertFalse(is_luhn_valid("0000000000000000"))

    def test_all_detectors_and_placeholder_consistency(self) -> None:
        red = TicketRedactor()
        jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U"
        raw_text = (
            f"User jane.doe@example.com called from (415) 555-2671. "
            f"Card 4242 4242 4242 4242 failed with non-luhn order 4242424242424243. "
            f"AWS key AKIAIOSFODNN7EXAMPLE and api_key=sk_live_9988776655. "
            f"Bearer tok_abc1234567890xyz and repeat Bearer tok_abc1234567890xyz. "
            f"JWT: {jwt}"
        )
        out = red.redact_text(raw_text)

        # Ensure every secret is removed
        self.assertNotIn("jane.doe@example.com", out)
        self.assertNotIn("(415) 555-2671", out)
        self.assertNotIn("4242 4242 4242 4242", out)
        self.assertNotIn("AKIAIOSFODNN7EXAMPLE", out)
        self.assertNotIn("sk_live_9988776655", out)
        self.assertNotIn("tok_abc1234567890xyz", out)
        self.assertNotIn(jwt, out)

        # Non-Luhn 16-digit order number must remain untouched
        self.assertIn("4242424242424243", out)

        # Placeholder consistency: repeated Bearer token gets #1 both times
        self.assertEqual(out.count("[REDACTED:BEARER_TOKEN#1]"), 2)
        self.assertIn("[REDACTED:EMAIL#1]", out)
        self.assertIn("[REDACTED:PHONE#1]", out)
        self.assertIn("[REDACTED:CARD_NUMBER#1]", out)
        self.assertIn("[REDACTED:AWS_KEY#1]", out)
        self.assertIn("[REDACTED:API_KEY#1]", out)
        self.assertIn("[REDACTED:JWT#1]", out)

        # Header redaction
        c_out = red.redact_header("Cookie", "sid=secret_cookie_123")
        sc_out = red.redact_header("Set-Cookie", "sid=secret_cookie_456; HttpOnly")
        auth_out = red.redact_header("Authorization", "Bearer tok_abc1234567890xyz")
        self.assertEqual(c_out, "[REDACTED:COOKIE#1]")
        self.assertEqual(sc_out, "[REDACTED:SET_COOKIE#1]")
        self.assertEqual(auth_out, "Bearer [REDACTED:BEARER_TOKEN#1]")


class TestHarParserAndTools(unittest.TestCase):
    def test_parser_malformed_base64_and_status_zero(self) -> None:
        red = TicketRedactor()
        secret_json = '{"token":"super_secret_body_tok_999","status":"failed"}'
        b64_body = base64.b64encode(secret_json.encode("utf-8")).decode("ascii")

        har_data = {
            "log": {
                "version": "1.2",
                "entries": [
                    "not_a_dict_entry",
                    {"request": "malformed_request_without_response"},
                    {
                        "pageref": "page_1",
                        "startedDateTime": "2026-11-25T10:00:00Z",
                        "time": 42.5,
                        "request": {
                            "method": "POST",
                            "url": "https://api.example.com/v1/login?api_key=url_secret_123",
                            "headers": [{"name": "Authorization", "value": "Bearer header_secret_987654321"}],
                            "postData": {"mimeType": "application/json", "text": '{"password":"my_password_123"}'},
                        },
                        "response": {
                            "status": -1,
                            "statusText": "",
                            "_failureText": "net::ERR_FAILED",
                            "headers": [{"name": "Set-Cookie", "value": "sess=xyz987"}],
                            "content": {
                                "mimeType": "application/json",
                                "encoding": "base64",
                                "text": b64_body,
                            },
                        },
                    },
                ],
                "_console": [
                    {
                        "timestamp": "2026-11-25T10:00:01Z",
                        "level": "error",
                        "message": "Auth failed for user admin@example.com",
                    }
                ],
            }
        }

        sidecar = [
            {
                "timestamp": "2026-11-25T10:00:02Z",
                "level": "error",
                "text": "Uncaught TypeError: Cannot read properties of null (reading 'map')",
                "url": "http://localhost:8001/",
            }
        ]
        parsed = parse_har(har_data, red, sidecar_console=sidecar)
        self.assertEqual(len(parsed.warnings), 2)
        self.assertEqual(len(parsed.entries), 1)
        self.assertEqual(len(parsed.console_entries), 2)

        ev = parsed.entries[0]
        self.assertEqual(ev.evidence_id, "R0000")
        self.assertEqual(ev.status, -1)
        self.assertEqual(ev.failure_text, "net::ERR_FAILED")
        self.assertNotIn("url_secret_123", ev.url)
        self.assertNotIn("my_password_123", ev.request_body_excerpt)
        self.assertNotIn("super_secret_body_tok_999", ev.response_body_excerpt)
        self.assertIn("[REDACTED:API_KEY", ev.response_body_excerpt)

        con = parsed.console_entries[0]
        self.assertEqual(con.evidence_id, "C0000")
        self.assertNotIn("admin@example.com", con.console_message)
        self.assertIn("TypeError", parsed.console_entries[1].console_message)

        # Ensure no secret leaks into any tool output
        store = EvidenceStore("Ticket from admin@example.com", parsed, red.redaction_counts)
        for tool_name, args in [
            ("list_failed_requests", {}),
            ("get_request", {"evidence_id": "R0000"}),
            ("search_entries", {"pattern": "REDACTED"}),
            ("get_timeline", {}),
            ("get_console_errors", {}),
            ("get_session_stats", {}),
        ]:
            out_json, _ = execute_tool_call(store, tool_name, args)
            for raw_secret in ("url_secret_123", "header_secret_987654321", "my_password_123", "super_secret_body_tok_999", "admin@example.com"):
                self.assertNotIn(raw_secret, out_json)

    def test_tools_validation_unknown_id_and_truncation(self) -> None:
        red = TicketRedactor()
        # Generate 80 entries to trigger truncation on get_timeline / list_failed_requests
        entries = []
        for i in range(80):
            entries.append({
                "pageref": "page_1",
                "startedDateTime": f"2026-11-25T10:00:{i % 60:02d}Z",
                "time": 100,
                "request": {"method": "GET", "url": f"https://api.example.com/item/{i}/" + ("x" * 120), "headers": []},
                "response": {"status": 500, "statusText": "Err", "headers": [], "content": {"mimeType": "text/plain", "text": "y" * 200}},
            })
        parsed = parse_har({"log": {"entries": entries}}, red)
        store = EvidenceStore("Ticket text", parsed)

        # Unknown evidence_id returns error dict without raising
        unknown_json, _ = execute_tool_call(store, "get_request", {"evidence_id": "R9999"})
        self.assertIn("error", json.loads(unknown_json))

        # Bad search field returns error dict without raising
        bad_field_json, _ = execute_tool_call(store, "search_entries", {"pattern": "item", "fields": ["invalid_field"]})
        self.assertIn("error", json.loads(bad_field_json))

        # Truncation flag on large tool output
        large_json, ids = execute_tool_call(store, "list_failed_requests", {"limit": 80})
        self.assertLessEqual(len(large_json), 5500)
        self.assertTrue(json.loads(large_json)["truncated"])
        self.assertGreater(len(ids), 0)


class TestValidator(unittest.TestCase):
    def setUp(self) -> None:
        red = TicketRedactor()
        har = {
            "log": {
                "entries": [
                    {
                        "startedDateTime": "2026-11-25T10:00:00Z",
                        "time": 50,
                        "request": {"method": "POST", "url": "https://api.example.com/pay"},
                        "response": {"status": 500, "statusText": "Error", "content": {"mimeType": "text/plain", "text": "fail"}},
                    },
                    {
                        "startedDateTime": "2026-11-25T10:00:01Z",
                        "time": 30,
                        "request": {"method": "GET", "url": "https://api.example.com/status"},
                        "response": {"status": 200, "statusText": "OK", "content": {"mimeType": "text/plain", "text": "ok"}},
                    },
                ]
            }
        }
        parsed = parse_har(har, red)
        self.store = EvidenceStore(
            redacted_ticket_text="The payment API fails with a 500 error. Steps to reproduce: clicked pay.",
            parse_result=parsed,
        )

    def test_valid_result_passes(self) -> None:
        res = PreflightResult(
            verdict=Verdict.ready,
            claims=[
                Claim(
                    claim_id="K1",
                    quote="The payment API fails with a 500 error.",
                    status=ClaimStatus.supported,
                    evidence_ids=["R0000"],
                    reasoning="HTTP 500 observed in R0000.",
                )
            ],
            missing_info=[],
            engineer_summary="Payment fails with HTTP 500 in R0000.",
            customer_reply="We have verified the log and escalated to engineering.",
        )
        rep = validate_preflight_result(res, self.store, retrieved_evidence_ids={"R0000"})
        self.assertTrue(rep.passed, rep.errors)

    def test_fabricated_and_unretrieved_id_rejected(self) -> None:
        # R9999 does not exist; R0001 exists in store but was not retrieved by tools
        res = PreflightResult(
            verdict=Verdict.ready,
            claims=[
                Claim(
                    claim_id="K1",
                    quote="The payment API fails with a 500 error.",
                    status=ClaimStatus.supported,
                    evidence_ids=["R9999", "R0001"],
                    reasoning="Bad citations.",
                )
            ],
            missing_info=[],
            engineer_summary="Summary.",
            customer_reply="Clean reply.",
        )
        rep = validate_preflight_result(res, self.store, retrieved_evidence_ids={"R0000"})
        self.assertFalse(rep.passed)
        self.assertTrue(any("non-existent evidence_id 'R9999'" in e for e in rep.errors))
        self.assertTrue(any("never retrieved in any tool result" in e for e in rep.errors))

    def test_non_substring_quote_inconsistent_verdict_and_leaked_reply(self) -> None:
        res = PreflightResult(
            verdict=Verdict.ready,  # Inconsistent with contradicted claim
            claims=[
                Claim(
                    claim_id="K1",
                    quote="This quote does not appear in the ticket at all.",
                    status=ClaimStatus.contradicted,
                    evidence_ids=["R0000"],
                    reasoning="Contradicted.",
                )
            ],
            missing_info=[MissingInfo(field="order_id", why_needed="Needed")],
            engineer_summary="Summary",
            customer_reply="See [REDACTED:EMAIL#1] and R0000 at https://api.example.com/pay",
        )
        rep = validate_preflight_result(res, self.store, retrieved_evidence_ids={"R0000"})
        self.assertFalse(rep.passed)
        joined = "\n".join(rep.errors)
        self.assertIn("not an exact substring", joined)
        self.assertIn("verdict MUST be 'contradicted_by_evidence'", joined)
        self.assertIn("must not contain '[REDACTED'", joined)
        self.assertIn("must not contain internal evidence IDs", joined)
        self.assertIn("must not contain raw URLs", joined)

    def test_curly_quotes_and_status_code_relevance_check(self) -> None:
        red = TicketRedactor()
        har = {
            "log": {
                "entries": [
                    {
                        "startedDateTime": "2026-11-25T10:00:00Z",
                        "time": 40,
                        "request": {"method": "POST", "url": "https://api.example.com/checkout"},
                        "response": {"status": 403, "statusText": "Forbidden", "content": {"mimeType": "text/plain", "text": "forbidden"}},
                    }
                ]
            }
        }
        parsed = parse_har(har, red)
        store = EvidenceStore(
            redacted_ticket_text="It didn't work — \"500 error\" the second I hit pay.",
            parse_result=parsed,
        )

        # 1. Curly quotes in claim.quote match straight quotes in ticket, but marking 500 claim 'supported'
        #    while citing a 403 request fails the status-code relevance check.
        bad_status_res = PreflightResult(
            verdict=Verdict.ready,
            claims=[
                Claim(
                    claim_id="K1",
                    quote="It didn\u2019t work \u2014 \u201c500 error\u201d the second I hit pay.",
                    status=ClaimStatus.supported,
                    evidence_ids=["R0000"],
                    reasoning="Wrongly marked supported on 403.",
                )
            ],
            missing_info=[],
            engineer_summary="Summary",
            customer_reply="Clean reply.",
        )
        rep1 = validate_preflight_result(bad_status_res, store, retrieved_evidence_ids={"R0000"})
        self.assertFalse(rep1.passed)
        self.assertTrue(any("claims HTTP status [500]" in e for e in rep1.errors), rep1.errors)

        # 2. Marking it 'contradicted' with curly quotes passes
        good_res = PreflightResult(
            verdict=Verdict.contradicted,
            claims=[
                Claim(
                    claim_id="K1",
                    quote="It didn\u2019t work \u2014 \u201c500 error\u201d the second I hit pay.",
                    status=ClaimStatus.contradicted,
                    evidence_ids=["R0000"],
                    reasoning="Log shows 403 Forbidden in R0000, not 500.",
                )
            ],
            missing_info=[],
            engineer_summary="R0000 returned 403.",
            customer_reply="Please send a fresh log when the error occurs.",
        )
        rep2 = validate_preflight_result(good_res, store, retrieved_evidence_ids={"R0000"})
        self.assertTrue(rep2.passed, rep2.errors)


class TestLedger(unittest.TestCase):
    def test_persistence_across_restarts_hard_stop_and_long_context(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_file = str(Path(tmpdir) / "ledger.sqlite")
            cfg = Settings(
                db_path=db_file,
                traces_dir=tmpdir,
                budget_stop_usd=9.00,
                mock_llm=False,
            )
            ledger1 = SpendLedger(cfg)

            # Standard tier cost check (<= 200K input tokens): 100K input ($0.01) + 100K output ($0.05) = $0.06
            std_cost = ledger1.compute_cost_usd(prompt_tokens=100_000, completion_tokens=100_000, cached_tokens=0)
            self.assertAlmostEqual(std_cost, 0.06, places=6)

            # Long-context tier (>200K input tokens applied to whole request):
            # 250K input (50K cached @ $0.012/M, 200K uncached @ $0.30/M) + 100K output @ $1.50/M
            # = (0.2 * 0.30) + (0.05 * 0.012) + (0.1 * 1.50) = 0.06 + 0.0006 + 0.15 = 0.2106
            long_cost = ledger1.compute_cost_usd(prompt_tokens=250_000, completion_tokens=100_000, cached_tokens=50_000)
            self.assertAlmostEqual(long_cost, 0.2106, places=6)

            ledger1.record_call(
                ticket_id="t-1",
                call_index=1,
                kind="tool_round",
                prompt_tokens=100_000,
                cached_tokens=0,
                completion_tokens=50_000,
                cost_usd=8.95,
                latency_ms=120.0,
                model="muse-ember-1.0",
                messages=[],
            )

            # Record a mock call and verify it is kept separate from live calls
            ledger1.record_call(
                ticket_id="t-mock",
                call_index=1,
                kind="tool_round",
                prompt_tokens=50_000,
                cached_tokens=0,
                completion_tokens=10_000,
                cost_usd=0.0,
                latency_ms=1.0,
                model="muse-ember-1.0",
                messages=[],
                is_mock=True,
            )

            # Instantiate a second SpendLedger pointing to the same SQLite file to verify persistence across restarts
            ledger2 = SpendLedger(cfg)
            self.assertAlmostEqual(ledger2.cumulative_spend_usd(), 8.95, places=5)
            summary = ledger2.get_summary()
            self.assertEqual(summary["total_calls"], 1)
            self.assertEqual(summary["mock_calls"], 1)

            # Calling assert_can_spend(0.06) must raise BudgetExhausted since 8.95 + 0.06 >= 9.00
            with self.assertRaises(BudgetExhausted):
                ledger2.assert_can_spend(0.06)


class TestAgentLoop(unittest.TestCase):
    def test_parallel_tool_loop_and_repair_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Settings(
                db_path=str(Path(tmpdir) / "agent.sqlite"),
                traces_dir=tmpdir,
                mock_llm=True,
                use_cache=False,
            )
            har = {
                "log": {
                    "entries": [
                        {
                            "startedDateTime": "2026-11-25T10:00:00Z",
                            "time": 110,
                            "request": {"method": "POST", "url": "https://app.acme.io/api/checkout"},
                            "response": {"status": 500, "statusText": "Error", "content": {"mimeType": "application/json", "text": '{"error":"db_down"}'}},
                        }
                    ]
                }
            }

            # 1. Standard MOCK_LLM=1 full multi-round parallel investigation
            agent = PreflightAgent(settings=cfg)
            outcome = asyncio.run(
                agent.check_ticket(
                    "Steps to reproduce: 1. Clicked Pay on /checkout for order ORD-100.\nThe checkout API fails with a 500 error.",
                    har,
                    ticket_id="test-standard",
                )
            )
            self.assertEqual(outcome.validation_status, "passed")
            self.assertIsNotNone(outcome.result)
            assert outcome.result is not None
            self.assertEqual(outcome.result.verdict, Verdict.ready)
            self.assertGreaterEqual(outcome.tool_calls_made, 4)

            # 2. Repair path test: inject a client that returns a truncated/invalid citation on 'final' and fixes it on 'repair'
            class ScriptedRepairClient(LLMClient):
                def __init__(self, s: Settings) -> None:
                    super().__init__(s)
                    self.call_count = 0

                async def complete(self, **kwargs: Any) -> LLMResponse:
                    self.call_count += 1
                    if self.call_count == 1:
                        return LLMResponse(
                            content=None,
                            tool_calls=[
                                ToolCallSpec(id="c1", name="list_failed_requests", arguments="{}"),
                                ToolCallSpec(id="c2", name="get_request", arguments='{"evidence_id":"R0000"}'),
                            ],
                        )
                    if self.call_count == 2:
                        return LLMResponse(content="Done investigating", tool_calls=[])
                    if self.call_count == 3:
                        # First final verdict deliberately cites fabricated R9999 and marks finish_reason='length'
                        bad = {
                            "verdict": "ready_to_escalate",
                            "claims": [
                                {
                                    "claim_id": "K1",
                                    "quote": "The checkout API fails with a 500 error.",
                                    "status": "supported",
                                    "evidence_ids": ["R9999"],
                                    "reasoning": "Bad ID.",
                                }
                            ],
                            "missing_info": [],
                            "engineer_summary": "Fails in R9999.",
                            "customer_reply": "Escalated.",
                        }
                        return LLMResponse(content=json.dumps(bad), tool_calls=[], finish_reason="length")
                    # Call 4 (repair): fixes R9999 -> R0000
                    fixed = {
                        "verdict": "ready_to_escalate",
                        "claims": [
                            {
                                "claim_id": "K1",
                                "quote": "The checkout API fails with a 500 error.",
                                "status": "supported",
                                "evidence_ids": ["R0000"],
                                "reasoning": "Fixed citation to R0000.",
                            }
                        ],
                        "missing_info": [],
                        "engineer_summary": "Fails in R0000.",
                        "customer_reply": "Escalated.",
                    }
                    return LLMResponse(content=json.dumps(fixed), tool_calls=[], finish_reason="stop")

            repair_agent = PreflightAgent(settings=cfg, client=ScriptedRepairClient(cfg))
            rep_outcome = asyncio.run(
                repair_agent.check_ticket(
                    "Steps to reproduce: 1. Clicked Pay.\nThe checkout API fails with a 500 error.",
                    har,
                    ticket_id="test-repair",
                )
            )
            self.assertEqual(rep_outcome.validation_status, "repaired")
            self.assertEqual(len(rep_outcome.validation_errors), 0)

            # 3. Max tool rounds cutoff test (MAX_TOOL_ROUNDS = 6)
            class InfiniteToolClient(LLMClient):
                async def complete(self, **kwargs: Any) -> LLMResponse:
                    if kwargs.get("response_format") is not None:
                        valid = {
                            "verdict": "ready_to_escalate",
                            "claims": [
                                {
                                    "claim_id": "K1",
                                    "quote": "The checkout API fails with a 500 error.",
                                    "status": "supported",
                                    "evidence_ids": ["R0000"],
                                    "reasoning": "Cutoff after max rounds.",
                                }
                            ],
                            "missing_info": [],
                            "engineer_summary": "R0000 500.",
                            "customer_reply": "Escalated.",
                        }
                        return LLMResponse(content=json.dumps(valid), tool_calls=[])
                    return LLMResponse(
                        content=None,
                        tool_calls=[ToolCallSpec(id="loop", name="list_failed_requests", arguments="{}")],
                    )

            cutoff_agent = PreflightAgent(settings=cfg, client=InfiniteToolClient(cfg))
            cutoff_outcome = asyncio.run(
                cutoff_agent.check_ticket(
                    "The checkout API fails with a 500 error.",
                    har,
                    ticket_id="test-cutoff",
                )
            )
            self.assertEqual(cutoff_outcome.tool_rounds_used, 6)
            self.assertEqual(cutoff_outcome.validation_status, "passed")

            # 4. tool_choice="none" raises ValueError before any HTTP request
            raw_client = LLMClient(cfg)
            with self.assertRaises(ValueError):
                asyncio.run(
                    raw_client.complete(
                        messages=[{"role": "user", "content": "hi"}],
                        tool_choice="none",
                    )
                )

            # 5. Truncated tool round (finish_reason="length", no tool_calls) is retried once with 2x max_tokens
            class TruncatedToolRoundClient(LLMClient):
                def __init__(self, s: Settings) -> None:
                    super().__init__(s)
                    self.calls: list[dict[str, Any]] = []

                async def complete(self, **kwargs: Any) -> LLMResponse:
                    self.calls.append(kwargs)
                    idx = len(self.calls)
                    if idx == 1:
                        # Round 1 initial attempt: truncated with no tool_calls
                        return LLMResponse(content="", tool_calls=[], finish_reason="length")
                    if idx == 2:
                        # Round 1 retry (should receive 2x tool_round_max_tokens) -> emits tool_calls
                        return LLMResponse(
                            content=None,
                            tool_calls=[ToolCallSpec(id="t1", name="list_failed_requests", arguments="{}")],
                            finish_reason="tool_calls",
                        )
                    if idx == 3:
                        # Round 2: finished tool investigation
                        return LLMResponse(content="Done.", tool_calls=[], finish_reason="stop")
                    # Call 4: final structured response
                    valid = {
                        "verdict": "ready_to_escalate",
                        "claims": [
                            {
                                "claim_id": "K1",
                                "quote": "The checkout API fails with a 500 error.",
                                "status": "supported",
                                "evidence_ids": ["R0000"],
                                "reasoning": "Confirmed after truncated tool round retry.",
                            }
                        ],
                        "missing_info": [],
                        "engineer_summary": "R0000 500.",
                        "customer_reply": "Escalated.",
                    }
                    return LLMResponse(content=json.dumps(valid), tool_calls=[], finish_reason="stop")

            trunc_client = TruncatedToolRoundClient(cfg)
            trunc_agent = PreflightAgent(settings=cfg, client=trunc_client)
            trunc_outcome = asyncio.run(
                trunc_agent.check_ticket(
                    "The checkout API fails with a 500 error.",
                    har,
                    ticket_id="test-trunc-retry",
                )
            )
            self.assertEqual(trunc_outcome.validation_status, "passed")
            self.assertEqual(trunc_outcome.tool_rounds_used, 1)
            self.assertEqual(trunc_outcome.tool_calls_made, 1)
            self.assertEqual(trunc_client.calls[0]["max_tokens"], cfg.tool_round_max_tokens)
            self.assertEqual(trunc_client.calls[1]["max_tokens"], cfg.tool_round_max_tokens * 2)
            self.assertEqual(trunc_outcome.finish_reasons, ["length", "tool_calls", "stop", "stop"])

    def test_real_playwright_recordings_end_to_end(self) -> None:
        from eval.score import run_evaluation

        real_dir = Path("fixtures/real")
        self.assertTrue((real_dir / "T03" / "session.har").exists())
        self.assertTrue((real_dir / "T05" / "console.json").exists())

        # Verify T03 real Playwright HAR status=-1 + _failureText + console.json discovery
        parsed_t03 = parse_har(real_dir / "T03" / "session.har", TicketRedactor())
        failed_t03 = [e for e in parsed_t03.entries if e.status <= 0]
        self.assertEqual(len(failed_t03), 1)
        self.assertEqual(failed_t03[0].status, -1)
        self.assertEqual(failed_t03[0].failure_text, "net::ERR_FAILED")
        self.assertGreaterEqual(len(parsed_t03.console_entries), 1)

        with tempfile.TemporaryDirectory() as tmpdir:
            cfg = Settings(
                db_path=str(Path(tmpdir) / "real_eval.sqlite"),
                traces_dir=tmpdir,
                mock_llm=True,
                use_cache=False,
            )
            summary = asyncio.run(
                run_evaluation(
                    eval_dir=real_dir,
                    report_path=Path(tmpdir) / "report.md",
                    json_out_path=Path(tmpdir) / "results.json",
                    use_cache=False,
                    settings=cfg,
                )
            )
            self.assertEqual(summary["tickets_evaluated"], 10)
            self.assertEqual(summary["invalid_citation_rate"], 0.0)
            self.assertEqual(summary["redaction_recall"], 1.0)
            self.assertEqual(summary["planted_secrets_tested"], 4)
            self.assertEqual(summary["planted_secrets_leaked"], 0)


if __name__ == "__main__":
    unittest.main()

