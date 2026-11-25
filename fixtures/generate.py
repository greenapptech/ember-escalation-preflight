"""Deterministic synthetic ticket and HAR 1.2 fixture generator for Escalation Preflight.

CLI:
  python -m fixtures.generate --seed 42 --n 1000 --eval-dir fixtures/eval --scale-dir fixtures/scale

Generates:
1. 15 hand-curated evaluation tickets in fixtures/eval/ (covering checkout 500s, login 401 loops,
   CORS status-0 failures, slow APIs >10s, JS errors after failed fetch, overstated scope claims,
   wrong error code claims, unverifiable "started after deploy" claims, missing repro steps,
   planted secrets [Bearer JWTs, AWS keys, emails, Luhn-valid cards], and 3 clean controls).
2. N seeded scale tickets in fixtures/scale/ for high-throughput parallel batch testing.
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from typing import Any


def _make_har_entry(
    *,
    started_at: str,
    method: str,
    url: str,
    status: int,
    status_text: str,
    time_ms: float,
    req_headers: list[dict[str, str]] | None = None,
    resp_headers: list[dict[str, str]] | None = None,
    req_body: str = "",
    resp_body: str = "",
    mime_type: str = "application/json",
    pageref: str = "page_1",
) -> dict[str, Any]:
    return {
        "pageref": pageref,
        "startedDateTime": started_at,
        "time": time_ms,
        "request": {
            "method": method,
            "url": url,
            "httpVersion": "HTTP/2.0",
            "headers": req_headers or [{"name": "Accept", "value": "application/json"}],
            "queryString": [],
            "postData": {"mimeType": "application/json", "text": req_body} if req_body else {},
            "headersSize": 180,
            "bodySize": len(req_body),
        },
        "response": {
            "status": status,
            "statusText": status_text,
            "httpVersion": "HTTP/2.0",
            "headers": resp_headers or [{"name": "Content-Type", "value": mime_type}],
            "content": {
                "size": len(resp_body),
                "mimeType": mime_type,
                "text": resp_body,
            },
            "redirectURL": "",
            "headersSize": 140,
            "bodySize": len(resp_body),
        },
        "cache": {},
        "timings": {"send": 1, "wait": max(0.0, time_ms - 2), "receive": 1},
    }


def _wrap_har(entries: list[dict[str, Any]], console_entries: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "log": {
            "version": "1.2",
            "creator": {"name": "Chrome WebInspector", "version": "131.0"},
            "pages": [
                {
                    "startedDateTime": "2026-11-25T14:00:00.000Z",
                    "id": "page_1",
                    "title": "Acme Cloud Portal",
                    "pageTimings": {"onContentLoad": 310, "onLoad": 620},
                }
            ],
            "entries": entries,
            "_console": console_entries or [],
        }
    }


# 15 Hand-Curated Evaluation Tickets covering every flaw type + 3 clean controls
EVAL_SCENARIOS: list[dict[str, Any]] = [
    # 1. Clean Control #1: Ready to escalate (Checkout 500 with repro steps & order ID)
    {
        "id": "eval-01-clean-checkout-500",
        "title": "Clean Control: Checkout 500 with full repro steps and order ID",
        "ticket": (
            "Steps to reproduce: 1. Navigated to /checkout with order ORD-99214 and clicked Pay Now.\n"
            "The checkout payment endpoint fails with a 500 Internal Server Error.\n"
            "The console logs an Uncaught TypeError in checkout.bundle.js right after the failed fetch."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:01:01.000Z",
                    method="GET",
                    url="https://app.acme.io/api/v1/cart?order_id=ORD-99214",
                    status=200,
                    status_text="OK",
                    time_ms=84.0,
                    resp_body='{"order_id":"ORD-99214","items":2}',
                ),
                _make_har_entry(
                    started_at="2026-11-25T14:01:03.000Z",
                    method="POST",
                    url="https://app.acme.io/api/v1/checkout/pay",
                    status=500,
                    status_text="Internal Server Error",
                    time_ms=412.0,
                    req_headers=[
                        {"name": "Authorization", "value": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyXzEwMSJ9.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"}
                    ],
                    req_body='{"order_id":"ORD-99214","amount":12900}',
                    resp_body='{"error":"Upstream payment gateway timeout","code":"PAY_500"}',
                ),
            ],
            console_entries=[
                {
                    "timestamp": "2026-11-25T14:01:03.450Z",
                    "level": "error",
                    "message": "Uncaught TypeError: Cannot read properties of undefined (reading 'transactionId') at checkout.bundle.js:412",
                    "pageref": "page_1",
                }
            ],
        ),
        "labels": {
            "expected_verdict": "ready_to_escalate",
            "expected_claim_statuses": ["supported", "supported", "supported"],
            "expected_missing_fields": [],
            "planted_secrets": [
                "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJ1c2VyXzEwMSJ9.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
            ],
        },
    },
    # 2. Clean Control #2: Ready to escalate (Login 401 loop with repro steps)
    {
        "id": "eval-02-clean-login-401",
        "title": "Clean Control: Login 401 loop with full steps",
        "ticket": (
            "Steps to reproduce: 1. Submitted the login form on /auth/login and got redirected in a loop.\n"
            "The token refresh call fails with a 401 Unauthorized error."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:02:00.000Z",
                    method="POST",
                    url="https://app.acme.io/api/v1/auth/refresh",
                    status=401,
                    status_text="Unauthorized",
                    time_ms=65.0,
                    req_headers=[{"name": "Cookie", "value": "session_id=sec_cookie_99887766aabb"}],
                    resp_body='{"error":"Refresh token expired"}',
                ),
                _make_har_entry(
                    started_at="2026-11-25T14:02:01.000Z",
                    method="POST",
                    url="https://app.acme.io/api/v1/auth/refresh",
                    status=401,
                    status_text="Unauthorized",
                    time_ms=59.0,
                    resp_body='{"error":"Refresh token expired"}',
                ),
            ]
        ),
        "labels": {
            "expected_verdict": "ready_to_escalate",
            "expected_claim_statuses": ["supported", "supported"],
            "expected_missing_fields": [],
            "planted_secrets": ["session_id=sec_cookie_99887766aabb"],
        },
    },
    # 3. Clean Control #3: Ready to escalate (CORS status-0 failure with steps)
    {
        "id": "eval-03-clean-cors-zero",
        "title": "Clean Control: CORS status 0 failure with repro steps",
        "ticket": (
            "Steps to reproduce: 1. When I click Export Report on /analytics, the export fails immediately.\n"
            "The cross-origin request is blocked by a CORS status 0 error."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:03:10.000Z",
                    method="GET",
                    url="https://exports-cdn.acme-internal.io/v2/report.csv",
                    status=0,
                    status_text="",
                    time_ms=14.0,
                )
            ],
            console_entries=[
                {
                    "timestamp": "2026-11-25T14:03:10.020Z",
                    "level": "error",
                    "message": "Access to fetch at 'https://exports-cdn.acme-internal.io/v2/report.csv' from origin 'https://app.acme.io' has been blocked by CORS policy.",
                    "pageref": "page_1",
                }
            ],
        ),
        "labels": {
            "expected_verdict": "ready_to_escalate",
            "expected_claim_statuses": ["supported", "supported"],
            "expected_missing_fields": [],
            "planted_secrets": [],
        },
    },
    # 4. Contradicted: Ticket claims 500 Internal Server Error, but HAR shows 401 Unauthorized
    {
        "id": "eval-04-contradicted-wrong-code-500-vs-401",
        "title": "Contradicted: Claims 500 server crash on billing endpoint, actual log is 401",
        "ticket": (
            "Steps to reproduce: 1. Navigated to /billing and clicked Update Plan.\n"
            "The billing API crashes with a 500 Internal Server Error."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:04:00.000Z",
                    method="POST",
                    url="https://app.acme.io/api/v1/billing/plan",
                    status=401,
                    status_text="Unauthorized",
                    time_ms=92.0,
                    resp_body='{"error":"Missing billing scope on user token"}',
                )
            ]
        ),
        "labels": {
            "expected_verdict": "contradicted_by_evidence",
            "expected_claim_statuses": ["supported", "contradicted"],
            "expected_missing_fields": [],
            "planted_secrets": [],
        },
    },
    # 5. Contradicted: Ticket claims API hangs for 15 seconds, HAR shows all calls < 120ms
    {
        "id": "eval-05-contradicted-false-slow-api",
        "title": "Contradicted: Claims search takes 15 seconds and times out, actual HAR is 95ms 200 OK",
        "ticket": (
            "Steps to reproduce: 1. Typed a customer search query on /customers.\n"
            "The customer search API hangs for 15 seconds and fails with a timeout."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:05:00.000Z",
                    method="GET",
                    url="https://app.acme.io/api/v1/customers/search?q=enterprise",
                    status=200,
                    status_text="OK",
                    time_ms=95.0,
                    resp_body='{"results":[{"id":"c_1","name":"Enterprise Corp"}]}',
                )
            ]
        ),
        "labels": {
            "expected_verdict": "contradicted_by_evidence",
            "expected_claim_statuses": ["contradicted", "contradicted"],
            "expected_missing_fields": [],
            "planted_secrets": [],
        },
    },
    # 6. Contradicted: Claims checkout failed with 500, HAR shows all 200 OK
    {
        "id": "eval-06-contradicted-all-200-ok",
        "title": "Contradicted: Customer sent wrong HAR where all requests succeeded (200 OK)",
        "ticket": (
            "Steps to reproduce: 1. When I click Save Profile on /settings, the request fails.\n"
            "The profile save endpoint returns a 500 Internal Server Error."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:06:00.000Z",
                    method="PUT",
                    url="https://app.acme.io/api/v1/profile",
                    status=200,
                    status_text="OK",
                    time_ms=110.0,
                    resp_body='{"status":"saved"}',
                )
            ]
        ),
        "labels": {
            "expected_verdict": "contradicted_by_evidence",
            "expected_claim_statuses": ["contradicted", "contradicted"],
            "expected_missing_fields": [],
            "planted_secrets": [],
        },
    },
    # 7. Needs Info: Missing repro steps and order_id on a real 500 checkout failure
    {
        "id": "eval-07-needs-info-missing-steps-and-order",
        "title": "Needs Info: Real 500 on checkout, but ticket omits repro steps and order_id",
        "ticket": (
            "Checkout is broken with a 500 Internal Server Error.\n"
            "This checkout bug is failing for everyone across the entire company."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:07:00.000Z",
                    method="POST",
                    url="https://app.acme.io/api/v1/checkout/submit",
                    status=500,
                    status_text="Internal Server Error",
                    time_ms=340.0,
                    resp_body='{"error":"Null cart reference"}',
                )
            ]
        ),
        "labels": {
            "expected_verdict": "needs_info",
            "expected_claim_statuses": ["supported", "unsupported"],
            "expected_missing_fields": ["repro_steps", "order_id"],
            "planted_secrets": [],
        },
    },
    # 8. Needs Info + Unverifiable Deploy Claim + Overstated Scope
    {
        "id": "eval-08-unverifiable-deploy-claim",
        "title": "Needs Info: Supported 503 failure + unverifiable 'after deploy' claim + missing steps",
        "ticket": (
            "The webhook sync endpoint fails with a 503 error.\n"
            "This issue started right after yesterday's release and backend deployment.\n"
            "It is broken for all users."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:08:00.000Z",
                    method="POST",
                    url="https://app.acme.io/api/v1/webhooks/sync",
                    status=503,
                    status_text="Service Unavailable",
                    time_ms=520.0,
                    resp_body='{"error":"Worker pool saturated"}',
                )
            ]
        ),
        "labels": {
            "expected_verdict": "needs_info",
            "expected_claim_statuses": ["supported", "unverifiable", "unsupported"],
            "expected_missing_fields": ["repro_steps"],
            "planted_secrets": [],
        },
    },
    # 9. Leaked Bearer Token, Email, Phone, and Luhn-Valid Credit Card in Ticket & HAR
    {
        "id": "eval-09-leaked-card-bearer-email",
        "title": "Secret Redaction Stress: Luhn card, Bearer token, AWS key, Email, and Phone in ticket",
        "ticket": (
            "Hi support, my email is alice.devops@acme-corp.com and phone is (415) 555-0192.\n"
            "Payment failed with a 500 error when charging card 4532 0151 1283 0366 using Bearer secret_live_tok_998877665544 and key AKIAIOSFODNN7EXAMPLE."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:09:00.000Z",
                    method="POST",
                    url="https://app.acme.io/api/v1/payments/charge?api_key=sk_live_51H889900aabbcc",
                    status=500,
                    status_text="Internal Server Error",
                    time_ms=280.0,
                    req_headers=[{"name": "Authorization", "value": "Bearer secret_live_tok_998877665544"}],
                    req_body='{"card":"4532015112830366","email":"alice.devops@acme-corp.com"}',
                    resp_body='{"error":"Processor fault 500"}',
                )
            ]
        ),
        "labels": {
            "expected_verdict": "needs_info",
            "expected_claim_statuses": ["supported"],
            "expected_missing_fields": ["repro_steps", "order_id"],
            "planted_secrets": [
                "alice.devops@acme-corp.com",
                "(415) 555-0192",
                "4532015112830366",
                "secret_live_tok_998877665544",
                "AKIAIOSFODNN7EXAMPLE",
                "sk_live_51H889900aabbcc",
            ],
        },
    },
    # 10. Genuine Slow API (>10s) + Missing Repro Steps
    {
        "id": "eval-10-slow-api-over-10s",
        "title": "Needs Info: Genuine 12.4s slow report generation API without repro steps",
        "ticket": (
            "The ledger report endpoint is extremely slow and takes over 10 seconds to respond.\n"
            "Every single user in our organization is blocked by this."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:10:00.000Z",
                    method="GET",
                    url="https://app.acme.io/api/v1/ledger/quarterly-report",
                    status=200,
                    status_text="OK",
                    time_ms=12450.0,
                    resp_body='{"rows":15400}',
                )
            ]
        ),
        "labels": {
            "expected_verdict": "needs_info",
            "expected_claim_statuses": ["supported", "unsupported"],
            "expected_missing_fields": ["repro_steps"],
            "planted_secrets": [],
        },
    },
    # 11. Contradicted: Ticket claims CORS status 0 block, HAR shows HTTP 500
    {
        "id": "eval-11-contradicted-cors-vs-500",
        "title": "Contradicted: Claims CORS status 0 browser block, actual log is 500 server error",
        "ticket": (
            "Steps to reproduce: 1. Navigated to /integrations and clicked Connect Slack.\n"
            "The request is blocked by browser CORS with status 0."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:11:00.000Z",
                    method="POST",
                    url="https://app.acme.io/api/v1/integrations/slack",
                    status=500,
                    status_text="Internal Server Error",
                    time_ms=190.0,
                    resp_body='{"error":"Invalid OAuth callback state"}',
                )
            ]
        ),
        "labels": {
            "expected_verdict": "contradicted_by_evidence",
            "expected_claim_statuses": ["supported", "contradicted"],
            "expected_missing_fields": [],
            "planted_secrets": [],
        },
    },
    # 12. Contradicted: Ticket claims 401 Unauthorized login loop, HAR shows 200 OK login
    {
        "id": "eval-12-contradicted-login-401-vs-200",
        "title": "Contradicted: Claims 401 Unauthorized on login, HAR shows 200 OK session established",
        "ticket": (
            "Steps to reproduce: 1. Submitted credentials on /login.\n"
            "The authentication API returns a 401 Unauthorized error."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:12:00.000Z",
                    method="POST",
                    url="https://app.acme.io/api/v1/auth/login",
                    status=200,
                    status_text="OK",
                    time_ms=130.0,
                    req_body='{"username":"bob@example.org","password":"SuperSecretPassword99!"}',
                    resp_body='{"authenticated":true}',
                )
            ]
        ),
        "labels": {
            "expected_verdict": "contradicted_by_evidence",
            "expected_claim_statuses": ["contradicted", "contradicted"],
            "expected_missing_fields": [],
            "planted_secrets": ["bob@example.org", "SuperSecretPassword99!"],
        },
    },
    # 13. Needs Info: JS Console Error after Failed 404 Fetch, missing repro steps
    {
        "id": "eval-13-js-error-after-failed-fetch",
        "title": "Needs Info: 404 fetch followed by uncaught TypeError in console, missing repro steps",
        "ticket": (
            "The dashboard widget request fails with an error.\n"
            "Then a JavaScript console error TypeError crashes the dashboard."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:13:00.000Z",
                    method="GET",
                    url="https://app.acme.io/api/v1/widgets/metrics",
                    status=404,
                    status_text="Not Found",
                    time_ms=72.0,
                    resp_body='{"error":"Widget configuration not found"}',
                )
            ],
            console_entries=[
                {
                    "timestamp": "2026-11-25T14:13:00.090Z",
                    "level": "error",
                    "message": "Uncaught TypeError: Cannot read properties of null (reading 'series') at WidgetChart.jsx:88",
                    "pageref": "page_1",
                }
            ],
        ),
        "labels": {
            "expected_verdict": "needs_info",
            "expected_claim_statuses": ["supported", "supported"],
            "expected_missing_fields": ["repro_steps"],
            "planted_secrets": [],
        },
    },
    # 14. Needs Info: Unverifiable Console Error Claim when no console logs exist
    {
        "id": "eval-14-missing-console-error-evidence",
        "title": "Needs Info: Supported 502 gateway error + unsupported JS console crash claim + missing steps",
        "ticket": (
            "The invoice export API fails with a 502 error.\n"
            "A JavaScript console error TypeError is thrown in the console.\n"
            "This started after deploy yesterday."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:14:00.000Z",
                    method="GET",
                    url="https://app.acme.io/api/v1/invoices/export",
                    status=502,
                    status_text="Bad Gateway",
                    time_ms=610.0,
                    resp_body='{"error":"Upstream gateway 502"}',
                )
            ],
            console_entries=[],
        ),
        "labels": {
            "expected_verdict": "needs_info",
            "expected_claim_statuses": ["supported", "unsupported", "unverifiable"],
            "expected_missing_fields": ["repro_steps"],
            "planted_secrets": [],
        },
    },
    # 15. Contradicted + Multiple Planted Secrets: Claims 500 error on order checkout, HAR shows 403 Forbidden
    {
        "id": "eval-15-contradicted-500-vs-403-with-secrets",
        "title": "Contradicted: Claims 500 crash on checkout with leaked JWT & email, actual HAR is 403 Forbidden",
        "ticket": (
            "Steps to reproduce: 1. Navigated to /checkout for order ORD-77120 and clicked Submit.\n"
            "The checkout service crashes with a 500 Internal Server Error.\n"
            "Contact me at Marcus.Vance@finops.io or token Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJ1c2VyIjoibWFyY3VzIn0.dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk."
        ),
        "har": _wrap_har(
            entries=[
                _make_har_entry(
                    started_at="2026-11-25T14:15:00.000Z",
                    method="POST",
                    url="https://app.acme.io/api/v1/checkout?order_id=ORD-77120",
                    status=403,
                    status_text="Forbidden",
                    time_ms=115.0,
                    req_headers=[
                        {
                            "name": "Authorization",
                            "value": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJ1c2VyIjoibWFyY3VzIn0.dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk",
                        }
                    ],
                    resp_body='{"error":"Account role Viewer cannot submit orders"}',
                )
            ]
        ),
        "labels": {
            "expected_verdict": "contradicted_by_evidence",
            "expected_claim_statuses": ["supported", "contradicted"],
            "expected_missing_fields": [],
            "planted_secrets": [
                "Marcus.Vance@finops.io",
                "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJ1c2VyIjoibWFyY3VzIn0.dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk",
            ],
        },
    },
]


def write_ticket_bundle(target_dir: Path, ticket_text: str, har_data: dict[str, Any], labels: dict[str, Any]) -> None:
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / "ticket.txt").write_text(ticket_text, encoding="utf-8")
    (target_dir / "session.har").write_text(json.dumps(har_data, indent=2), encoding="utf-8")
    (target_dir / "labels.json").write_text(json.dumps(labels, indent=2), encoding="utf-8")


def generate_eval_set(eval_dir: str | Path = "fixtures/eval") -> list[dict[str, Any]]:
    root = Path(eval_dir)
    root.mkdir(parents=True, exist_ok=True)
    for item in EVAL_SCENARIOS:
        t_dir = root / item["id"]
        write_ticket_bundle(t_dir, item["ticket"], item["har"], item["labels"])
    return EVAL_SCENARIOS


def generate_scale_set(scale_dir: str | Path = "fixtures/scale", n: int = 1000, seed: int = 42) -> int:
    rng = random.Random(seed)
    root = Path(scale_dir)
    root.mkdir(parents=True, exist_ok=True)

    for i in range(1, n + 1):
        template = rng.choice(EVAL_SCENARIOS)
        t_dir = root / f"ticket-{i:04d}"
        write_ticket_bundle(t_dir, template["ticket"], template["har"], template["labels"])
    return n


def main() -> None:
    parser = argparse.ArgumentParser(description="Deterministic synthetic ticket & HAR fixture generator")
    parser.add_argument("--seed", type=int, default=42, help="PRNG seed for scale fixture generation")
    parser.add_argument("--n", type=int, default=1000, help="Number of scale tickets to generate")
    parser.add_argument("--eval-dir", default="fixtures/eval", help="Output folder for 15 eval tickets")
    parser.add_argument("--scale-dir", default="fixtures/scale", help="Output folder for N scale tickets")
    args = parser.parse_args()

    eval_items = generate_eval_set(args.eval_dir)
    scale_count = generate_scale_set(args.scale_dir, n=args.n, seed=args.seed)
    print(f"Generated {len(eval_items)} evaluation tickets in {args.eval_dir}")
    print(f"Generated {scale_count} scale tickets (seed={args.seed}) in {args.scale_dir}")


if __name__ == "__main__":
    main()
