# Escalation Preflight — Muse Ember Hackathon (Meta Model API)

**Demo video (3 min):** https://youtu.be/329en1lk8xs  ·  **Model:** `muse-ember-1.0` via Meta Model API  ·  **Total live spend for every result below:** ≈ $1.84 of $10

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

1. **Unit economics that make 100% triage coverage affordable.** Meta prices `muse-ember-1.0` at $0.10 / 1M input tokens, $0.004 / 1M cached input tokens, and $0.50 / 1M output tokens. The system prompt and 6 tool definitions are byte-identical across tickets, so repeat calls hit the cached-prefix tier.
   - **Measured on the 10 real recordings:** $0.0027 per ticket, 9.0 s mean latency.
   - **Measured at scale (1,000 synthetic tickets):** **$0.00156 per ticket ($1.56 total)**, with **80.6% of input tokens served from cache**.
2. **Parallel tool calling + strict JSON-schema output.** Instead of pasting a large HAR file into the prompt, Ember investigates selectively with `list_failed_requests`, `get_request`, `search_entries`, `get_timeline`, `get_console_errors`, and `get_session_stats`, then returns a schema-validated `PreflightResult`. Across 1,000 tickets it averaged 5.74 tool calls per ticket.
3. **Reasoning effort is a cost dial.** Ember's default `reasoning_effort` is `max`. On ticket T01, `max` cost $0.0104 and took 37.9 s, with 3 calls cut off by the token limit. `low` cost $0.0028 and took 11 s, with the same correct verdict. All results here use `low`.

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
python -m eval.score --eval-dir fixtures/real --no-cache --report eval/report_live.md --json-out eval/results_live.json
python -m eval.score --eval-dir fixtures/eval --no-cache --report eval/report_eval15.md --json-out eval/results_eval15.json
```

### Run the Concurrent Batch Runner

```bash
python -m app.batch fixtures/scale --concurrency 8 --limit 1000 --no-cache --out batch_report_1000.json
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

## 4. Evaluation (10 real browser recordings)

Accuracy is measured on **10 hand-written tickets with real Playwright HAR + console recordings** of the Ember Supply Co. demo store (`fixtures/real/T01..T10`). Tickets use everyday customer wording. Labels were written before any model run and have not been changed.

**Measured Nov 29, 2026 · `reasoning_effort=low` · prompt v1 (final).**

| Metric (n=10) | Rules baseline | Muse Ember |
|---|---|---|
| Strict verdict accuracy | 1/10 | **8/10** |
| Lenient verdict accuracy | 6/10 | **9/10** |
| Claim status accuracy | 14/31 (45.2%) | **27/31 (87.1%)** |
| Contradictions caught | 1/5 | **5/5** |
| Invalid citations | 0% | **0% (0/85)** |
| Secrets leaked to model | 0/4 | **0/4** |
| Cost / latency per ticket | $0 / 73 ms | $0.0027 / 9.0 s |

**Misses (v1):**
- **T07:** Ember asked for the browser version and returned `needs_info` instead of `ready_to_escalate` (lenient pass).
- **T03:** Ember marked "no error" as contradicted. The likely cause is a console CORS error the customer never saw; this has not been confirmed from the trace.

**Why the template set is not used for accuracy.** On the 15 synthetic template tickets (`fixtures/eval/`), the word-matching rules baseline scores **15/15**, but on the real recordings it scores **1/10**. The templates use the same phrases the rules look for ("console error", "after deploy", "everyone"), so they reward keyword matching. We report accuracy on the real recordings only, and use the templates for cost, speed, and consistency (Section 5).

### Prompt v2 experiment (tested, then reverted)

After reviewing v1's errors, we added one rule: "absence of evidence is *unsupported*, never *contradicted*." Because this rule was written after seeing errors on these same tickets, it was tested on the same data it was designed to fix.

| Metric | v1 (final) | v2 (reverted) |
|---|---|---|
| Real: strict verdict | 8/10 | 7/10 |
| Real: lenient verdict | 9/10 | 9/10 |
| Real: claim status | 27/31 (87.1%) | 24/31 (77.4%) |
| Real: contradictions caught | 5/5 | 4/5 |
| Templates: strict verdict | — | 11/15 |
| Cost per real ticket | $0.0027 | $0.0027 |

v2 fixed the template it targeted (`eval-14`), but it did not fix T03, and it lost the T09 contradiction. We reverted to v1 because catching contradictions is the core job. Each ticket ran once, so one-ticket differences may be noise (see the consistency numbers in Section 5).

Reproduce:
```bash
MOCK_LLM=0 python -m eval.score --eval-dir fixtures/real --no-cache --report eval/report_live.md --json-out eval/results_live.json
```

---

## 5. Scale Run (1,000 tickets, `app.batch`)

> **Honesty note:** `fixtures/scale/` is **synthetic**. It is the 15 labeled template tickets from `fixtures/eval/`, sampled with replacement (seed 42). It measures **cost, latency, throughput, schema reliability, and consistency on repeated inputs**, not accuracy on 1,000 different tickets. Accuracy claims come from Section 4.

**Measured Dec 1, 2026 · prompt v1 · `reasoning_effort=low` · concurrency 8 · cache off.**

| Metric | 100 tickets | 1,000 tickets |
|---|---|---|
| Processed / budget stop | 100 / no | **1,000 / no** |
| Schema validation pass | 100% (7 repaired) | **100% (955 first try, 45 repaired)** |
| Total spend | $0.1754 | **$1.5593** |
| Mean / median cost per ticket | $0.00175 / $0.00171 | **$0.00156 / $0.00154** |
| p50 / p95 latency | 7.9 s / 11.4 s | **7.9 s / 12.3 s** |
| Wall time | 106 s | **17.9 min (~56 tickets/min)** |
| Mean tool calls per ticket | 5.76 | **5.74** |
| Cached-token share | 67.1% | **80.6%** |
| Verdict matches template label | 76/100 | **811/1,000 (81.1%)** |
| Same verdict on identical input | — | **92.2%** |
| Contradicted tickets caught | — | **418/418 (100%)** |
| False "contradicted" calls | — | **123/582 (21.1%)** |

**Per-template results (1,000 run):**
- **100% correct on 9 templates:** all 6 contradicted templates (`eval-04, 05, 06, 11, 12, 15`) and 3 needs-info templates (`eval-07, 08, 10`).
- **Weak spot 1, over-calling "contradicted":** `eval-14` (58/64 wrong: claims a console error, the console log is empty) and `eval-02` (59/70 wrong: claims a redirect loop, the HAR has no redirects). Together they account for 117 of the 123 false contradictions. We consider the `eval-02` label (`ready_to_escalate`) debatable, since the loop is not shown in the HAR, but it was not changed.
- **Weak spot 2, over-asking:** clean tickets are often marked `needs_info` because Ember asks for the browser version: `eval-03` 30 ready / 29 needs_info, `eval-01` 48 / 16.
- **Robustness:** 2 calls hit the token limit (`finish_reason: "length"`). Both recovered on the automatic retry, and no ticket failed.

Reproduce:
```bash
python -m fixtures.generate --seed 42 --n 1000
MOCK_LLM=0 python -m app.batch fixtures/scale --concurrency 8 --limit 1000 --no-cache --out batch_report_1000.json
```

---

## 6. Budget Summary & Reproduction of Trace

- **Hard Cap:** `$10.00` lifetime budget.
- **Automatic Ledger Stop (`BUDGET_STOP_USD`):** `$9.00` enforced in `SpendLedger.assert_can_spend()` before every API call, leaving a `$1.00` safety buffer.
- **Per-Ticket Cap (`PER_TICKET_CAP_USD`):** `$0.02` maximum per ticket; aborts immediately with `validation_status="budget_exceeded"` if reached.
- **Mock vs. Live Separation:** `SpendLedger` separates `MOCK_LLM=1` runs (`is_mock=1`, written to `traces/mock-trace-YYYYMMDD.jsonl`) from live `MOCK_LLM=0` runs (`is_mock=0`, written to `traces/trace-YYYYMMDD.jsonl`) so mock tests never pollute live token or spend summaries.
- **Reproducing the Submission Trace:** Every live call appends a complete JSONL record (`ts`, `ticket_id`, `call_index`, `kind`, `model`, `usage`, `cost_usd`, `latency_ms`, redacted `messages`, `tool_calls`, `response`) to `traces/trace-YYYYMMDD.jsonl`. Run `python -m app.ledger export` or click **Export Trace Bundle** in the UI to generate `traces/ledger_export.json`.
- **Actual spend for every result in this README:** ≈ $1.84 of the $10 credit (1,000-ticket run $1.56; 100-ticket run $0.18; evals and smoke tests ≈ $0.10). The $9.00 ledger stop was never reached.
- **Submission trace:** `submission/trace-*.jsonl` (every live call) and `submission/ledger_export.json`.

---

## 6b. Live API Findings

Found by running against the live API and confirmed in Meta's docs:

1. **`tool_choice` accepts only `"auto"`.** Any other value returns HTTP 400 (https://dev.meta.ai/docs/tool-calling). Tools combined with `response_format: json_schema` are allowed. The client now always sends `"auto"`, and it runs any tool calls returned on the final or repair rounds, up to `max_tool_rounds`.
2. **`max_tokens` is deprecated; use `max_completion_tokens`** (https://dev.meta.ai/docs/api-reference/chat-completions/schemas). An 800-token round limit caused `finish_reason: "length"` stalls. The fix was 2,000 / 2,400-token limits, plus one retry at double the limit.
3. **`reasoning_effort` defaults to `max`** (https://dev.meta.ai/docs/muse-ember). Setting it to `low` cut cost 3.7x on T01 with the same verdict. It can be overridden with `TOOL_ROUND_REASONING_EFFORT` and `FINAL_REASONING_EFFORT`.
4. **Windows:** SQLite connections must be closed explicitly, otherwise you get WinError 32 (file in use). This was fixed with a context manager in `app/ledger.py` and `app/cache.py`.

---

## 7. Demo Video
**Video:** https://youtu.be/329en1lk8xs (3 min, recorded live against `muse-ember-1.0`)
Shows: T02 contradiction (customer says 500, HAR shows 403) · T10 secret redaction before model contact · 10-ticket real eval (1/10 → 8/10) · 1,000-ticket scale report ($1.56) + live batch · trace export.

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
- **VERIFIED LIVE (Nov 29 – Dec 1, `MOCK_LLM=0`):**
  - `finish_reason` and reasoning-token handling against `https://api.meta.ai/v1/chat/completions`. Per-ticket `finish_reasons` are in `batch_report_1000.json`; 2 `"length"` cutoffs recovered on retry.
  - Playwright HAR (including status -1 + `_failureText`) and `console.json` sidecars, verified by the live eval on the 10 real recordings.
  - Cached-token reporting: 80.6% cached share over 9.37M input tokens on the 1,000 run. The client reads `usage.cached_tokens` or `usage.prompt_tokens_details.cached_tokens`, whichever the API returns.
- **KNOWN LIMITATIONS:**
  - Ember over-calls "contradicted" when evidence is missing rather than conflicting (Section 5, weak spot 1).
  - Ember often asks for the browser version even on tickets that are ready (T07, `eval-03`).
  - Accuracy is measured on 10 real recordings. That's enough to show the gap to the rules baseline, but too few for precise percentages.

---

## 8b. Hardening Roadmap
Not yet implemented, listed by priority:
1. **"No console data" vs. "no console errors."** Standard HAR 1.2 has no console log; this project records a separate `console.json` sidecar. When it's empty or missing, `get_console_errors` returns an empty list without saying whether console data was captured. Planned: a `console_capture_available` flag so missing data is reported as *unverifiable*, not *contradicted*.
2. **Validate conclusions, not just citations.** The validator checks that evidence IDs exist and quotes match, but cannot check whether a conclusion follows from the evidence. Planned: tag each statement as OBSERVED / INFERRED / HYPOTHESIS, and reject hypotheses written as facts.
3. **Untrusted-data boundary.** Ticket text and HAR bodies are untrusted and could contain prompt injection. Mitigated today by six read-only tools with no shell, network, or write access. Planned: explicit evidence delimiters and an instruction to treat evidence as data only.
4. **Atomic budget reservation.** The $9.00 stop is checked before each call but not reserved atomically, so up to `concurrency` in-flight calls (≈ a few cents) can exceed it. The $1.00 buffer covers this. Planned: reserve max call cost, then reconcile.
5. **Input limits.** Add maximum HAR size, entry count, and nesting depth.
Already in place: field-level redaction during HAR parsing (not raw-text), truncation flags with total counts.

---

## 9. Future Work: Ticket-to-Pull-Request
**Not built yet.** A proposed extension.
Escalation Preflight already produces two outputs that a coding agent can use directly:
- an **engineer summary** with facts only, each cited to a HAR record (e.g. `R0003`)
- a **verdict** that decides whether a code fix is needed at all
**Proposed flow:**
1. Only tickets marked `ready_to_escalate` move forward.
2. The engineer summary and cited evidence records are passed to a coding agent with access to the codebase.
3. The agent locates the failing endpoint from the cited request, drafts a fix, and opens a pull request that links back to the ticket and evidence IDs.
4. An engineer reviews and merges. Nothing is merged automatically.
**Why preflight comes first:** in T02 the customer reported a "500 crash," but the evidence showed a 403 permissions error. That's an account-role setting, not a code bug, so no pull request should be opened. Preflight keeps a code agent from "fixing" problems that aren't in the code.
