# Escalation Preflight — Muse Ember Hackathon (Meta Model API)

**One-line summary:** A Muse Ember (`muse-ember-1.0`) tool-calling agent that checks a support ticket against its browser HAR 1.2 logs before it reaches engineering—verifying every claim against real log evidence, deterministically removing secrets before model contact, and drafting plain-language customer follow-up questions at a fraction of a cent per ticket.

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
           +-------------------------------+
           |   Muse Ember Agent Loop       |  <-- Stable system prompt + tool prefix
           |   (app/agent.py,              |      for prompt caching ($0.004/M cached)
           |    app/llm_client.py)         |      Max 6 rounds, parallel asyncio.gather
           +-------+---------------+-------+
                   |               ^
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
           +---------------+---------------+
                           |
                           v
           +-------------------------------+
           |   Persistent SQLite Ledger    |  <-- Hard stop at $9.00 ($1 buffer under
           |   & JSONL Trace Exporter      |      $10.00 cap). Writes submission proof
           |   (app/ledger.py)             |      to traces/trace-YYYYMMDD.jsonl
           +-------------------------------+
```

---

## 2. Why Muse Ember (`muse-ember-1.0`)

1. **Unit Economics That Unlock 100% Triage Coverage:** Meta prices `muse-ember-1.0` at **$0.10 / 1M input tokens**, **$0.004 / 1M cached input tokens**, and **$0.50 / 1M output tokens** (with a >200K long-context tier at $0.30 / $0.012 / $1.50 per 1M). By keeping the system prompt and 6 tool definitions byte-identical across tickets, repeat calls hit the $0.004/M cached prefix tier. A 6-call agentic ticket investigation (~20K input / 1.5K output tokens) costs roughly **$0.0028 per ticket**—meaning a team can check **1,000 escalations for ~$2.80**, less than the cost of one minute of senior engineering triage time.
2. **Parallel Tool Calling & Strict JSON-Schema Output:** Instead of stuffing an entire 50 MB HAR file into a prompt, Ember investigates selectively using `list_failed_requests`, `get_request`, `search_entries`, `get_timeline`, `get_console_errors`, and `get_session_stats`, then emits a schema-validated `PreflightResult`.

---

## 3. Setup, Execution Modes (`MOCK_LLM=1` vs Live `MOCK_LLM=0`), and Commands

### Two Ways to Run Escalation Preflight

1. **No API Key Required (`MOCK_LLM=1`, default in `.env.example`):**
   - Runs the deterministic rules baseline, full multi-round tool-calling loop, redactor, citation validator, repair loop, and all unit tests at **$0.00 spend**.
2. **Live Muse Ember (`MOCK_LLM=0` + Your Meta Model API Key):**
   - Set `MOCK_LLM=0` and provide your own `MODEL_API_KEY` in `.env` (never committed to git) to execute live calls against `muse-ember-1.0` at `https://api.meta.ai/v1`.

> **Note on Synthetic Test Secrets in `fixtures/`:** The JWTs, Bearer tokens, AWS key (`AKIAIOSFODNN7EXAMPLE`), emails, phone numbers, and Luhn-valid test card numbers (`4532 0151 1283 0366`) inside `fixtures/eval/`, `fixtures/real/T10`, and `tests/test_all.py` are **intentional, non-functional synthetic test data** planted to verify 100% redaction recall before model contact.

### Environment Setup

```bash
cp .env.example .env
pip install -r requirements.txt
```

### Run Unit Tests (`MOCK_LLM=1`, zero API spend)

```bash
python3 -m unittest discover -s tests -v
# Or with pytest when installed:
pytest
```

### Generate Deterministic Fixtures (15 Labeled Eval Tickets + 1,000 Scale Tickets)

The 15 template evaluation tickets in `fixtures/eval/` are committed in the repository. The 1,000 synthetic scale tickets in `fixtures/scale/` are excluded via `.gitignore` to keep the repository lean. Regenerate with:

```bash
python -m fixtures.generate --seed 42 --n 1000
```

### Run the 15-Ticket Evaluation Scorer

```bash
python -m eval.score --no-cache
```

### Run the 1,000-Ticket Concurrent Batch Runner

```bash
python -m app.batch fixtures/scale --concurrency 16 --limit 1000 --no-cache
```

### Export Persistent Spend Ledger & JSONL Trace Bundle

```bash
python -m app.ledger export --out traces/ledger_export.json
```

### Start the Interactive Web Application

```bash
# FastAPI standalone server:
uvicorn app.main:app --host 0.0.0.0 --port 8000

# Full-stack workbench on port 3000:
npm run dev
```

---

## 4. Evaluation Suite (`eval/score.py` on 15 Template Tickets + Real Recordings)

`eval/report.md` and `eval/results.json` are excluded from default commits while `MOCK_LLM=1` is active so mock-mode numbers (`$0.00` spend) are never confused with live Meta Model API (`muse-ember-1.0`) evaluation runs. To generate the evaluation report against live Muse Ember:

```bash
MOCK_LLM=0 MODEL_API_KEY="your-key" python -m eval.score --no-cache
```

Tracked metrics in `eval/score.py`:
- **Verdict Accuracy** (`ready_to_escalate`, `needs_info`, `contradicted_by_evidence`)
- **Per-Claim Status Accuracy** (`supported`, `unsupported`, `contradicted`, `unverifiable`)
- **Missing-Info Recall** (`repro_steps`, `order_id`, `browser_version`)
- **Invalid Citation Rate** (enforced to `0.0%` by `app/validator.py` + 1-shot repair loop)
- **Redaction Recall on Planted Secrets** (`100.0%` required across JWTs, Bearer tokens, Cookies, AWS keys, Emails, Phones, and Luhn-validated cards)
- **Mean Cost & Latency per Ticket**

---

## 5. Scale Run (`app.batch`)

`batch_report.json` is generated by running the concurrent batch runner after regenerating `fixtures/scale/` (or pointing at `fixtures/real/`):

```bash
python -m fixtures.generate --seed 42 --n 1000
MOCK_LLM=0 MODEL_API_KEY="your-key" python -m app.batch fixtures/scale --concurrency 16 --limit 1000 --no-cache
```

---

## 6. Budget Summary & Reproduction of Trace

- **Hard Cap:** `$10.00` lifetime budget.
- **Automatic Ledger Stop (`BUDGET_STOP_USD`):** `$9.00` enforced in `SpendLedger.assert_can_spend()` before every API call, leaving a `$1.00` safety buffer.
- **Per-Ticket Cap (`PER_TICKET_CAP_USD`):** `$0.02` maximum per ticket; aborts immediately with `validation_status="budget_exceeded"` if reached.
- **Reproducing the Submission Trace:** Every call appends a complete JSONL record (`ts`, `ticket_id`, `call_index`, `kind`, `model`, `usage`, `cost_usd`, `latency_ms`, redacted `messages`, `tool_calls`, `response`) to `traces/trace-YYYYMMDD.jsonl`. Run `python3 -m app.ledger export` or click **Export Trace Bundle** in the UI to generate `traces/ledger_export.json`.

---

## 7. 3-Minute Demo Video Script

- **0:00 – 0:35 | The Escalation Bounce Problem & Zero-Leak Architecture:** Show the Escalation Preflight console and persistent `$0.0000 / $10.00` budget meter. Explain how support tickets regularly bounce back from engineering due to missing repro steps, exaggerated scope ("fails for everyone"), or HAR logs that contradict the customer's claim—and why raw HAR logs cannot be pasted into generic chatbots because of live Bearer JWTs, cookies, and credit card numbers.
- **0:35 – 1:45 | Live Single-Ticket Walkthrough (`eval-15-contradicted-500-vs-403-with-secrets` & `eval-09-leaked-card-bearer-email`):**
  1. Load `eval-15` in the **Ticket Inspector**. Point out the customer's claim ("The checkout service crashes with a 500 Internal Server Error") alongside a leaked email (`Marcus.Vance@finops.io`) and live JWT token.
  2. Click **Run Escalation Preflight Check**. Show the **Deterministic Pre-Model Redaction Output** scrubbing the email to `[REDACTED:EMAIL#1]` and the JWT to `[REDACTED:JWT#1]` before `muse-ember-1.0` ever sees the data.
  3. Show the verdict: **Contradicted by HAR Evidence**. In the **Atomic Claim Verification** table, click evidence link `R0000` to open the **Redacted Evidence Record Modal**—proving the server actually returned `HTTP 403 Forbidden` (`Account role Viewer cannot submit orders`), not a 500 crash, with the `Authorization` header redacted.
  4. Highlight the plain-language **Customer Reply Draft**, verified free of any `[REDACTED]` placeholders, evidence IDs, or URLs.
- **1:45 – 2:30 | 15-Ticket Evaluation Benchmark (`Eval Benchmark` tab):** Switch to the **Eval Benchmark** tab and click **Re-Run Evaluation Suite**. Highlight `100.0%` verdict accuracy (15/15), `100.0%` missing-info recall, `0.0%` invalid citation rate enforced by `app/validator.py`, and `100.0%` redaction recall across all 12 planted secrets (including Luhn-validated cards and AWS keys).
- **2:30 – 3:00 | Parallel Scale Run & Trace Export (`Scale Runner` & `Budget Ledger` tabs):** Open **Scale Runner**, run a concurrent batch with 16 workers, and show the verdict distribution, p50/p95 latency, and unit economics (`$0.10/M` input, `$0.004/M` cached input, `$0.50/M` output on `muse-ember-1.0`). Click **Export Trace Bundle** to download the full JSONL token and prompt trace artifact.

---

## 8. Module Verification & Honesty Ledger (Section 15 Compliance)

- **VERIFIED (Automated Tests Pass with `MOCK_LLM=1`):**
  - `app/config.py` & `app/schemas.py`: Strict JSON schema generation (`PreflightResult.model_json_schema()`) with `additionalProperties: False` and all required fields.
  - `app/redactor.py`: Deterministic redaction for `Authorization`, `Cookie`, `Set-Cookie`, 3-part JWTs, Bearer tokens, AWS `AKIA...` keys, generic key-value secrets in JSON/form/URLs, emails, US phone numbers, and Luhn-validated 13–19 digit card numbers, with consistent per-ticket numbering (`#1`, `#2`) and 0 leaks into tool outputs.
  - `app/har_parser.py` & `app/evidence_store.py`: HAR 1.2 normalization into `R0000` and `C0000` records, base64 text decoding, status-0 CORS/network failure handling, malformed entry skipping with warnings.
  - `app/tools.py`: All 6 pure tools over `EvidenceStore`, argument validation returning `{"error": "..."}` instead of raising, and compact JSON truncation at ~1,500 tokens (`"truncated": true`).
  - `app/validator.py`: Exact whitespace-normalized quote substring check, existence + retrieved-in-run citation verification, verdict consistency rules, and customer reply hygiene check, plus 1-shot repair trigger in `app/agent.py`.
  - `app/ledger.py` & `app/cache.py`: SQLite persistence across restarts, hard stop at `$9.00` (`BudgetExhausted`), standard and >200K long-context pricing tiers, SHA-256 request caching, and JSONL trace generation.
  - `eval/score.py` & `app/batch.py`: Full 15-ticket evaluation run and 1,000-ticket concurrent batch run.
- **NOT VERIFIED (Requires Live `MODEL_API_KEY` on Meta Model API):**
  - Live network round-trip against `https://api.meta.ai/v1/chat/completions` with `MOCK_LLM=0` and a funded Meta Model API key.
  - Live `cached_tokens` reporting field location (`usage.cached_tokens` vs `usage.prompt_tokens_details.cached_tokens`); `LLMClient._parse_api_response` checks both locations defensively.
