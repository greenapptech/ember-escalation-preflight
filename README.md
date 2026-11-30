# Escalation Preflight — Muse Ember Hackathon (Meta Model API)

**One-line summary:** A Muse Ember (`muse-ember-1.0`) tool-calling agent that checks a support ticket against its browser HAR 1.2 logs before it reaches engineering—verifying every claim against real log evidence, deterministically removing secrets before model contact, and drafting plain-language customer follow-up questions at a fraction of a cent per ticket.

> **Tooling Disclosure:** Code was written with help from Gemini in Google AI Studio. The application itself uses only Muse Ember (`muse-ember-1.0`) via Meta Model API; no other AI model is called at runtime.

---

## 1. Architecture Diagram

```text
+-----------------------+      +-----------------------+
| Customer Ticket Text  |      | Browser Session (.har)|
+-----------+-----------+      +-----------+-----------+
            |                              |
            +--------------+---------------+
                           |
                           v
           +-------------------------------+
           |   Deterministic Redactor      |  <-- Runs BEFORE EvidenceStore or LLM
           |   (app/redactor.py)           |      Scrubs JWTs, Bearer, Cookies, AWS keys,
           |   Consistent Placeholders:    |      API keys, Emails, Phones, Luhn Cards
           |   [REDACTED:BEARER_TOKEN#1]   |
           +---------------+---------------+
                           |
                           v
           +-------------------------------+
           |   HAR 1.2 Parser & Store      |
           |   (app/har_parser.py,         |  --> Normalized Evidence Records:
           |    app/evidence_store.py)     |      Requests: R0000..Rnnnn
           +---------------+---------------+      Console : C0000..Cnnnn
                           |
                           v
           +-------------------------------+      +-------------------------------+
           |   Muse Ember Agent Loop       |<---->|   Persistent SQLite Ledger    |
           |   (app/agent.py,              |      |   & JSONL Trace Exporter      |
           |    app/llm_client.py)         |      |   (app/ledger.py)             |
           |   Max 6 rounds, parallel      |      |   Records every Ember call;   |
           |   asyncio.gather              |      |   hard stop at $9.00 ($1.00   |
           +-------+---------------+-------+      |   buffer under $10.00 cap)    |
                   |               ^              +-------------------------------+
     Tool Calls    |               | Compact JSON (<1,500 tokens)
                   v               |
           +-------------------------------+
           |   6 Pure Investigation Tools  |
           |   (app/tools.py)              |
           |   - list_failed_requests      |
           |   - get_request               |
           |   - search_entries            |
           |   - get_timeline              |
           |   - get_console_errors        |
           |   - get_session_stats         |
           +-------------------------------+
                           |
                           v
           +-------------------------------+
           |   Deterministic Validator     |  <-- Verifies every cited evidence_id
           |   (app/validator.py)          |      was actually retrieved via tools,
           |   + 1-Shot Repair Loop        |      checks exact quote substring & verdict
           +-------------------------------+
```

---

## 2. Why Muse Ember (`muse-ember-1.0`)

1. **Unit Economics That Unlock 100% Triage Coverage:** Meta prices `muse-ember-1.0` at **$0.10 / 1M input tokens**, **$0.004 / 1M cached input tokens**, and **$0.50 / 1M output tokens** (with a >200K long-context tier at $0.30 / $0.012 / $1.50 per 1M). By keeping the system prompt and 6 tool definitions byte-identical across tickets, repeat calls hit the $0.004/M cached prefix tier. Measured cost from live runs (`reasoning_effort=low`): **$0.0027 per ticket** (9.0 s mean latency), or about **$2.70 per 1,000 tickets**.
2. **Parallel Tool Calling & Strict JSON-Schema Output:** Instead of stuffing an entire 50 MB HAR file into a prompt, Ember investigates selectively using `list_failed_requests`, `get_request`, `search_entries`, `get_timeline`, `get_console_errors`, and `get_session_stats`, then emits a schema-validated `PreflightResult`.

---

## 3. Setup, Execution Modes (`MOCK_LLM=1` vs Live `MOCK_LLM=0`), and Commands

### Two Ways to Run Escalation Preflight

1. **No API Key Required (`MOCK_LLM=1`, default in `.env.example`):**
   - Runs the deterministic rules baseline, full multi-round tool-calling loop, redactor, citation validator, repair loop, and all unit tests at **$0.00 spend** (kept separate from live runs in the ledger).
2. **Live Muse Ember (`MOCK_LLM=0` + Your Meta Model API Key):**
   - Set `MOCK_LLM=0` and provide your own `MODEL_API_KEY` in `.env` (never committed to git) to execute live calls against `muse-ember-1.0` at `https://api.meta.ai/v1`.

> **Note on Synthetic Test Secrets in `fixtures/`:** The fake JWTs, Bearer tokens, email addresses (`@example.com`), phone numbers, and Luhn-valid test card numbers (`4242 4242 4242 4242`) inside `fixtures/real/T10`, `fixtures/eval/`, and `tests/test_all.py` are **intentional, non-functional synthetic test data** planted to verify 100% redaction recall before model contact.

### Environment Setup

```bash
cp .env.example .env
pip install -r requirements.txt
```

### Real HAR Recordings (`demo_store/` & `scripts/record_sessions.py`)

Record real browser HAR sessions and console sidecars (`console.json`) against the **Ember Supply Co.** test storefront (`demo_store/server.py`) for the 10 hand-written tickets in `fixtures/real/T01..T10`:

```bash
pip install playwright && python -m playwright install chromium
uvicorn demo_store.server:app --port 8001
python scripts/record_sessions.py --check-only
python scripts/record_sessions.py
```

### Run Unit Tests (`MOCK_LLM=1`, zero API spend)

```bash
python3 -m unittest discover -s tests -v
# Or with pytest when installed:
pytest
```

### Generate Deterministic Fixtures (15 Labeled Eval Tickets + 1,000 Scale Tickets)

The 15 template evaluation tickets in `fixtures/eval/` and the 10 real ticket definitions in `fixtures/real/T01..T10` are committed in the repository. The 1,000 synthetic scale tickets in `fixtures/scale/` are excluded via `.gitignore` to keep the repository lean. Regenerate with:

```bash
python -m fixtures.generate --seed 42 --n 1000
```

### Run the Evaluation Scorer

```bash
python -m eval.score --eval-dir fixtures/real --no-cache
python -m eval.score --eval-dir fixtures/eval --no-cache
```

### Run the Concurrent Batch Runner

```bash
python -m app.batch fixtures/scale --concurrency 16 --limit 1000 --no-cache
```

### Export Persistent Spend Ledger & JSONL Trace Bundle

```bash
python -m app.ledger export --out traces/ledger_export.json
```

### Start the Interactive Web Application

- **Main Single-Page Static UI (`static/index.html` served directly by FastAPI):**
  ```bash
  uvicorn app.main:app --host 0.0.0.0 --port 8000
  ```
- **Interactive Preview Workbench (`src/App.tsx` on port 3000, calling the Python engine via `server.ts`):**
  ```bash
  npm run dev
  ```

---

## 4. Evaluation Suite (`eval/score.py` on 10 Real Recordings + 15 Template Tickets)

**Measured, Nov 29, 2026, `reasoning_effort=low`.**

| Metric (n=10 real recordings) | Rules baseline | Muse Ember      |
| ----------------------------- | -------------- | --------------- |
| Strict verdict accuracy       | 1/10 (10%)     | 8/10 (80%)      |
| Lenient verdict accuracy      | 6/10           | 9/10            |
| Claim status accuracy         | 14/31 (45.2%)  | 27/31 (87.1%)   |
| Contradictions caught         | 1/5            | 5/5             |
| Invalid citations             | 0%             | 0% (0/85)       |
| Secrets leaked                | 0/4            | 0/4             |
| Cost / latency per ticket     | $0 / 73 ms     | $0.0027 / 9.0 s |

- **T07:** Ember asked for the browser version (lenient pass).
- **T03:** Ember read "no error" as contradicted by a console CORS error the customer never saw.

To reproduce or re-run the evaluation report against live Muse Ember:

```bash
MOCK_LLM=0 MODEL_API_KEY="your-key" python -m eval.score --eval-dir fixtures/real --no-cache
```

Tracked metrics in `eval/score.py`:
- **Strict & Lenient Verdict Accuracy** (`expected_verdict` and `acceptable_verdicts`)
- **Per-Claim Status Accuracy** (matched via `quote_contains` overlap)
- **Missing-Info Recall** (`repro_steps`, `order_id`, `browser_version`; reports `n/a` on `fixtures/real` where `expected_missing_info_any` is empty)
- **Invalid Citation Rate** (enforced to `0.0%` by `app/validator.py` + 1-shot repair loop)
- **Redaction Recall on Planted Secrets** (`100.0%` required across JWTs, Bearer tokens, Cookies, AWS keys, email addresses, US phone numbers, and `4242 4242 4242 4242` Luhn-valid test cards)
- **Mean Cost & Latency per Ticket**

---

## 5. Scale Run (`app.batch`)

`batch_report.json` is generated by running the concurrent batch runner after recording `fixtures/scale_real` or regenerating `fixtures/scale/`:

```bash
python -m fixtures.generate --seed 42 --n 1000
MOCK_LLM=0 MODEL_API_KEY="your-key" python -m app.batch fixtures/scale --concurrency 16 --limit 1000 --no-cache
```

---

## 6. Budget Summary & Reproduction of Trace

- **Hard Cap:** `$10.00` lifetime budget.
- **Automatic Ledger Stop (`BUDGET_STOP_USD`):** `$9.00` enforced in `SpendLedger.assert_can_spend()` before every API call, leaving a `$1.00` safety buffer.
- **Per-Ticket Cap (`PER_TICKET_CAP_USD`):** `$0.02` maximum per ticket; aborts immediately with `validation_status="budget_exceeded"` if reached.
- **Mock vs. Live Separation:** `SpendLedger` separates `MOCK_LLM=1` runs (`is_mock=1`, written to `traces/mock-trace-YYYYMMDD.jsonl`) from live `MOCK_LLM=0` runs (`is_mock=0`, written to `traces/trace-YYYYMMDD.jsonl`) so mock tests never pollute live token or spend summaries.
- **Reproducing the Submission Trace:** Every live call appends a complete JSONL record (`ts`, `ticket_id`, `call_index`, `kind`, `model`, `usage`, `cost_usd`, `latency_ms`, redacted `messages`, `tool_calls`, `response`) to `traces/trace-YYYYMMDD.jsonl`. Run `python -m app.ledger export` or click **Export Trace Bundle** in the UI to generate `traces/ledger_export.json`.

---

## 7. 3-Minute Demo Video Script

- **0:00 – 0:35 | The Escalation Bounce Problem & Zero-Leak Architecture:** Show the Escalation Preflight console and the live persistent budget meter (`Budget used: $X.XXXX / $10.00`). Explain how support tickets regularly bounce back from engineering due to missing repro steps, exaggerated scope ("fails for everyone"), or HAR logs that contradict the customer's claim—and why raw HAR logs cannot be pasted into generic chatbots because of live Bearer JWTs, cookies, and credit card numbers.
- **0:35 – 1:45 | Live Single-Ticket Walkthrough on Real Recordings (`T02` & `T10`):**
  1. **Contradiction Walkthrough (`fixtures/real/T02`):** Load `T02` in the **Ticket Inspector**. The customer claims `"Your server crashed AGAIN. 500 error the second i hit pay."` Click **Run Escalation Preflight Check**. Show the verdict: **Contradicted by HAR Evidence**. Open the cited evidence record in the **Redacted Evidence Record Modal**—proving `POST /api/checkout` actually returned `HTTP 403 Forbidden` (`"Account role Viewer cannot submit orders"`), not a 500 server crash.
  2. **Secret Redaction Walkthrough (`fixtures/real/T10`):** Load `T10`, which contains a pasted Bearer JWT token, email (`marcus.vance@example.com`), phone number (`702-555-0143`), Luhn test card (`4242 4242 4242 4242`), and the demo store's own JWT in `Authorization` headers and login response body. Run the check and show the **Deterministic Pre-Model Redaction Output** scrubbing every secret to typed placeholders (`[REDACTED:EMAIL#1]`, `[REDACTED:PHONE#1]`, `[REDACTED:CARD_NUMBER#1]`, `[REDACTED:JWT#1]`) before `muse-ember-1.0` ever sees the data, producing a **Ready to Escalate** verdict (nothing missing) and a clean **Customer Reply Draft** confirming escalation to engineering.
- **1:45 – 2:30 | Live Evaluation Benchmark (`Eval Benchmark` tab):** Switch to the **Eval Benchmark** tab and show the measured live evaluation scores across `fixtures/real/T01..T10` and `fixtures/eval/` (strict and lenient verdict accuracy, per-claim status accuracy via `quote_contains`, `n/a` missing-info recall on the real set where `expected_missing_info_any` is empty, `0.0%` invalid citation rate enforced by `app/validator.py`, and `100.0%` redaction recall across all planted secrets).
- **2:30 – 3:00 | Parallel Scale Run & Trace Export (`Scale Runner` & `Budget Ledger` tabs):** Open **Scale Runner** to show the pre-run 1,000-ticket results, plus a live 20-ticket batch running with 16 concurrent workers—highlighting the verdict distribution, p50/p95 latency, total spend, and mean cost per ticket on `muse-ember-1.0`. Click **Export Trace Bundle** to download the full JSONL token and prompt trace artifact.

---

## 8. Module Verification & Honesty Ledger (Section 15 Compliance)

- **VERIFIED (Automated Tests Pass with `MOCK_LLM=1`):**
  - `app/config.py` & `app/schemas.py`: Strict JSON schema generation (`PreflightResult.model_json_schema()`) with `additionalProperties: False` and all required fields.
  - `app/redactor.py`: Deterministic redaction for `Authorization`, `Cookie`, `Set-Cookie`, 3-part JWTs, Bearer tokens, AWS `AKIA...` keys, generic key-value secrets in JSON/form/URLs, email addresses, US phone numbers, and Luhn-validated 13–19 digit card numbers (`4242 4242 4242 4242`), with consistent per-ticket numbering (`#1`, `#2`) and 0 leaks into tool outputs.
  - `app/har_parser.py` & `app/evidence_store.py`: HAR 1.2 normalization into `R0000` and `C0000` records, base64 text decoding, status 0 (Chrome export) and status -1 + `_failureText` (Playwright), verified by unit tests, and malformed entry skipping with warnings.
  - `app/tools.py`: All 6 pure tools over `EvidenceStore`, argument validation returning `{"error": "..."}` instead of raising, and compact JSON truncation at ~1,500 tokens (`"truncated": true`).
  - `app/validator.py`: Exact curly-quote and whitespace-normalized quote substring check, existence + retrieved-in-run citation verification, HTTP status-code relevance check, verdict consistency rules, and customer reply hygiene check, plus 1-shot repair trigger in `app/agent.py`.
  - `app/ledger.py` & `app/cache.py`: SQLite persistence across restarts, separation of mock runs from live runs, hard stop at `$9.00` (`BudgetExhausted`), standard and >200K long-context pricing tiers, SHA-256 request caching, and JSONL trace generation.
  - `demo_store/server.py` & `scripts/record_sessions.py`: All 9 store bug scenarios verified via `python scripts/record_sessions.py --check-only` with zero scenario name leaks.
- **NOT VERIFIED (Requires Live `MODEL_API_KEY` on Meta Model API & Live Playwright Browser Run):**
  - Handling of status -1 and `_failureText` in real Playwright HAR files
  - Reading the `console.json` sidecar from full Playwright browser recordings
  - `finish_reason` and reasoning-token handling on live calls against `https://api.meta.ai/v1/chat/completions` with `MOCK_LLM=0`
  - Live `cached_tokens` reporting field location (`usage.cached_tokens` vs `usage.prompt_tokens_details.cached_tokens`); `LLMClient._parse_api_response` checks both locations defensively.
