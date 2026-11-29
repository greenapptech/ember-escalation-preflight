#!/usr/bin/env python3
"""Record real browser HAR sessions against the Ember Supply Co. demo store.

For each ticket folder in fixtures/real/ (T01..T10), this script:
- Sets the store's bug scenario through the control endpoint (outside the browser,
  so the scenario name never appears in the HAR).
- Opens Chromium with Playwright, records a full HAR, and replays the steps listed
  in that ticket's labels.json -> "recording".
- Saves session.har and console.json (Chrome HAR exports do not include console logs).
- Checks the HAR for the expected evidence and for ground-truth leaks.

No AI model is used. Nothing here calls Meta Model API.

Usage:
  python scripts/record_sessions.py                  # record all tickets in fixtures/real
  python scripts/record_sessions.py --only T02 T08   # record specific tickets
  python scripts/record_sessions.py --headed         # watch the browser
  python scripts/record_sessions.py --check-only     # API checks only, no browser
  python scripts/record_sessions.py --scale 200 --out fixtures/scale_real

Requires: pip install playwright && python -m playwright install chromium
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

try:
    from playwright.sync_api import Page, TimeoutError as PWTimeout, sync_playwright
except ImportError:
    Page = Any  # type: ignore[misc,assignment]
    PWTimeout = TimeoutError  # type: ignore[misc,assignment]
    sync_playwright = None  # type: ignore[assignment]

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_FIXTURES = ROOT / "fixtures" / "real"

SCENARIOS = {
    "happy_path",
    "checkout_500",
    "role_403",
    "cors_coupon",
    "slow_shipping",
    "js_error_payment",
    "login_401_loop",
    "checkout_intermittent",
    "validation_422",
}

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

CLIENT_HINTS = {
    "sec-ch-ua": '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
}

# Strings that must never appear in a recorded HAR (ground-truth leak check).
LEAK_MARKERS = sorted(SCENARIOS) + ["__control"]


# ---------------------------------------------------------------------------
# Control endpoint helpers (plain HTTP, never through the browser)
# ---------------------------------------------------------------------------
def _http(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 30.0,
) -> tuple[int, Any]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={"Content-Type": "application/json", **(headers or {})},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode() or "null"
            return r.status, json.loads(raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode() or "null"
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, raw


def set_scenario(base: str, scenario: str) -> None:
    if scenario not in SCENARIOS:
        raise SystemExit(f"Unknown scenario '{scenario}'")
    status, body = _http("POST", f"{base}/__control/scenario", {"scenario": scenario})
    if status != 200:
        raise SystemExit(f"Could not set scenario {scenario}: HTTP {status} {body}")


def wait_for_store(base: str, seconds: float = 15.0) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            if _http("GET", f"{base}/__control/health", timeout=2)[0] == 200:
                return
        except Exception:
            pass
        time.sleep(0.5)
    raise SystemExit(
        f"Demo store is not reachable at {base}. Start it with: "
        f"uvicorn demo_store.server:app --port 8001"
    )


# ---------------------------------------------------------------------------
# --check-only: verify the store matches DEMO_STORE_SPEC.md without a browser
# ---------------------------------------------------------------------------
def check_store(base: str) -> bool:
    ok = True

    def expect(label: str, got: int, want: int) -> None:
        nonlocal ok
        mark = "PASS" if got == want else "FAIL"
        ok &= got == want
        print(f"  [{mark}] {label}: got {got}, want {want}")

    def login() -> str:
        _, b = _http("POST", f"{base}/api/login", {"email": "check@example.com", "password": "x"})
        return (b or {}).get("token", "")

    print("Checking demo store against spec...")
    for scen in [
        "happy_path",
        "checkout_500",
        "role_403",
        "validation_422",
        "checkout_intermittent",
        "login_401_loop",
        "js_error_payment",
        "slow_shipping",
        "cors_coupon",
    ]:
        set_scenario(base, scen)
        print(f"- {scen}")
        tok = login()
        auth = {"Authorization": f"Bearer {tok}"}
        if not tok.startswith("eyJ") or tok.count(".") != 2:
            ok = False
            print("  [FAIL] login token is not JWT-shaped")
        if scen == "login_401_loop":
            expect("GET /api/me", _http("GET", f"{base}/api/me", headers=auth)[0], 401)
            continue
        expect("GET /api/me", _http("GET", f"{base}/api/me", headers=auth)[0], 200)
        if scen == "js_error_payment":
            _, b = _http("GET", f"{base}/api/payment-config")
            ok &= isinstance(b, dict) and b.get("methods") is None
            print(
                f"  [{'PASS' if isinstance(b, dict) and b.get('methods') is None else 'FAIL'}] "
                f"payment-config methods is null"
            )
            continue
        if scen == "slow_shipping":
            t0 = time.time()
            _http("GET", f"{base}/api/shipping-quote?zip=89101", timeout=30)
            dt = time.time() - t0
            ok &= dt >= 10
            print(f"  [{'PASS' if dt >= 10 else 'FAIL'}] shipping-quote took {dt:.1f}s (want >= 10s)")
            continue
        if scen == "cors_coupon":
            req = urllib.request.Request(
                f"{base}/api/coupons",
                method="OPTIONS",
                headers={
                    "Origin": "http://localhost:8001",
                    "Access-Control-Request-Method": "POST",
                },
            )
            try:
                with urllib.request.urlopen(req, timeout=5) as r:
                    acao = r.headers.get("Access-Control-Allow-Origin")
            except urllib.error.HTTPError as e:
                acao = e.headers.get("Access-Control-Allow-Origin")
            ok &= acao is None
            print(f"  [{'PASS' if acao is None else 'FAIL'}] coupons preflight has no ACAO header")
            continue
        want = {
            "happy_path": 200,
            "checkout_500": 500,
            "role_403": 403,
            "validation_422": 422,
            "checkout_intermittent": 500,
        }[scen]
        body = {"zip": "89101", "coupon": None}
        expect("POST /api/checkout", _http("POST", f"{base}/api/checkout", body, auth)[0], want)
        if scen == "checkout_intermittent":
            expect(
                "POST /api/checkout (2nd)",
                _http("POST", f"{base}/api/checkout", body, auth)[0],
                200,
            )

    set_scenario(base, "happy_path")
    with urllib.request.urlopen(f"{base}/", timeout=5) as r:
        html = r.read().decode()
    leaks = [m for m in LEAK_MARKERS if m in html]
    ok &= not leaks
    print(f"  [{'PASS' if not leaks else 'FAIL'}] index.html leaks no scenario names {leaks or ''}")
    print("ALL CHECKS PASSED" if ok else "SOME CHECKS FAILED")
    return ok


# ---------------------------------------------------------------------------
# Browser steps
# ---------------------------------------------------------------------------
def run_step(page: Page, base: str, step: list[Any]) -> None:
    action, args = step[0], step[1:]

    if action == "open":
        page.goto(f"{base}/", wait_until="networkidle")

    elif action == "login":
        email = args[0]
        page.fill("#email", email)
        page.fill("#password", args[1] if len(args) > 1 else "hunter2-demo")
        with page.expect_response("**/api/me", timeout=15_000):
            page.click("#login-btn")
        page.wait_for_timeout(800)

    elif action == "add":
        with page.expect_response("**/api/cart"):
            page.click(f'button[data-sku="{args[0]}"]')

    elif action == "coupon":
        page.fill("#coupon-input", args[0])
        page.click("#apply-coupon-btn")
        page.wait_for_timeout(2_000)  # request may fail (CORS), so don't wait on a response

    elif action == "shipping":
        page.fill("#zip-input", args[0])
        with page.expect_response("**/api/shipping-quote**", timeout=30_000):
            page.click("#get-shipping-btn")

    elif action == "checkout":
        with page.expect_response("**/api/payment-config"):
            page.click("#checkout-btn")
        page.wait_for_timeout(800)

    elif action == "pay":
        with page.expect_response("**/api/checkout", timeout=15_000):
            page.click("#pay-btn")
        page.wait_for_timeout(800)

    elif action == "reload":
        page.reload(wait_until="networkidle")

    elif action == "wait":
        page.wait_for_timeout(int(args[0]))

    else:
        raise ValueError(f"Unknown step '{action}'")


def record_session(pw: Any, base: str, labels: dict[str, Any], out_dir: Path, headed: bool) -> dict[str, Any]:
    rec = labels["recording"]
    set_scenario(base, rec["scenario"])
    har_path = out_dir / "session.har"
    console: list[dict[str, Any]] = []

    browser = pw.chromium.launch(headless=not headed, slow_mo=150 if headed else 0)
    context = browser.new_context(
        record_har_path=str(har_path),
        record_har_content="embed",
        record_har_mode="full",
        viewport={"width": 1280, "height": 800},
        # Realistic desktop UA; the default "HeadlessChrome/Linux" would contradict tickets like T05.
        user_agent=rec.get("user_agent", DEFAULT_UA),
        extra_http_headers=CLIENT_HINTS,
    )
    page = context.new_page()
    page.on(
        "console",
        lambda m: console.append(
            {
                "level": m.type,
                "text": m.text,
                "url": (m.location or {}).get("url", ""),
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
            }
        ),
    )
    page.on(
        "pageerror",
        lambda e: console.append(
            {
                "level": "error",
                "text": f"Uncaught {getattr(e, 'name', 'Error')}: {getattr(e, 'message', e)}",
                "url": page.url,
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime()),
            }
        ),
    )

    errors: list[str] = []
    try:
        for step in rec["steps"]:
            try:
                run_step(page, base, step)
            except PWTimeout as exc:
                errors.append(f"step {step}: timeout ({exc.message.splitlines()[0]})")
    finally:
        context.close()  # writes the HAR
        browser.close()

    (out_dir / "console.json").write_text(json.dumps(console, indent=2))
    return {"errors": errors, **verify_har(har_path, console, rec.get("expect", []))}


# ---------------------------------------------------------------------------
# HAR verification
# ---------------------------------------------------------------------------
def verify_har(har_path: Path, console: list[dict[str, Any]], expectations: list[dict[str, Any]]) -> dict[str, Any]:
    raw = har_path.read_text(encoding="utf-8")
    har = json.loads(raw)
    entries = har["log"]["entries"]
    seen = [(e["request"]["method"], e["request"]["url"], e["response"]["status"]) for e in entries]

    failures = []
    for exp in expectations:
        if "console_contains" in exp:
            if not any(exp["console_contains"] in c["text"] for c in console):
                failures.append(f"console missing '{exp['console_contains']}'")
            continue
        matches = [s for s in seen if exp["path"] in s[1] and s[0] == exp.get("method", s[0])]
        if "status" in exp:
            matches = [s for s in matches if s[2] == exp["status"]]
        if "min_count" in exp and len(matches) < exp["min_count"]:
            failures.append(
                f"want >= {exp['min_count']} x {exp.get('method', '')} {exp['path']} "
                f"status {exp.get('status', 'any')}, got {len(matches)}"
            )
        elif "min_count" not in exp and not matches:
            failures.append(
                f"missing {exp.get('method', '')} {exp['path']} status {exp.get('status', 'any')}"
            )
        if "min_time_ms" in exp:
            slow = [
                e
                for e in entries
                if exp["path"] in e["request"]["url"] and e["time"] >= exp["min_time_ms"]
            ]
            if not slow:
                failures.append(f"no {exp['path']} request >= {exp['min_time_ms']} ms")

    leaks = [m for m in LEAK_MARKERS if m in raw]
    if "HeadlessChrome" in raw:
        failures.append("HAR user agent says HeadlessChrome")
    if leaks:
        failures.append(f"ground-truth leak in HAR: {leaks}")
    return {"entries": len(entries), "size_kb": round(len(raw) / 1024, 1), "failures": failures}


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def ticket_dirs(root: Path, only: list[str] | None) -> list[Path]:
    dirs = sorted(p for p in root.iterdir() if (p / "labels.json").exists())
    return [d for d in dirs if not only or d.name in only]


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--base-url", default="http://localhost:8001")
    ap.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    ap.add_argument("--only", nargs="*")
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--check-only", action="store_true")
    ap.add_argument("--scale", type=int, default=0, help="record N sessions cycling through the tickets")
    ap.add_argument("--out", type=Path, default=ROOT / "fixtures" / "scale_real")
    ap.add_argument("--skip-slow", action="store_true", help="skip slow_shipping in --scale runs")
    args = ap.parse_args()

    base = args.base_url.rstrip("/")
    wait_for_store(base)
    if args.check_only:
        return 0 if check_store(base) else 1

    if sync_playwright is None:
        raise SystemExit(
            "Playwright is required to record browser sessions: "
            "pip install playwright && python -m playwright install chromium"
        )

    sources = ticket_dirs(args.fixtures, args.only)
    if not sources:
        raise SystemExit(f"No ticket folders with labels.json under {args.fixtures}")

    jobs: list[tuple[Path, Path]] = []  # (source ticket dir, output dir)
    if args.scale:
        pool = [
            d
            for d in sources
            if not (
                args.skip_slow
                and json.loads((d / "labels.json").read_text())["recording"]["scenario"]
                == "slow_shipping"
            )
        ]
        args.out.mkdir(parents=True, exist_ok=True)
        for i in range(args.scale):
            src = pool[i % len(pool)]
            dst = args.out / f"S{i:04d}-{src.name}"
            dst.mkdir(exist_ok=True)
            shutil.copy(src / "ticket.txt", dst / "ticket.txt")
            shutil.copy(src / "labels.json", dst / "labels.json")
            jobs.append((src, dst))
    else:
        jobs = [(d, d) for d in sources]

    summary = []
    with sync_playwright() as pw:
        for n, (src, dst) in enumerate(jobs, 1):
            labels = json.loads((src / "labels.json").read_text())
            t0 = time.time()
            res = record_session(pw, base, labels, dst, args.headed)
            status = "OK" if not res["failures"] and not res["errors"] else "CHECK"
            print(
                f"[{n}/{len(jobs)}] {dst.name:<16} {labels['recording']['scenario']:<22} "
                f"{res['entries']:>3} entries {res['size_kb']:>7} KB  {time.time() - t0:5.1f}s  {status}"
            )
            for msg in res["errors"] + res["failures"]:
                print(f"      - {msg}")
            summary.append({"ticket": dst.name, "status": status, **res})

    bad = [s for s in summary if s["status"] != "OK"]
    report = (args.out if args.scale else args.fixtures) / "recording_report.json"
    report.write_text(json.dumps(summary, indent=2))
    print(f"\n{len(summary) - len(bad)}/{len(summary)} sessions recorded cleanly. Report: {report}")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
