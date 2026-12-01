# Escalation Preflight — Evaluation Report

- **Model**: `muse-ember-1.0` (`MOCK_LLM=0`)
- **Tickets Evaluated**: `15`
- **Strict Verdict Accuracy**: `73.3%` (11/15)
- **Lenient Verdict Accuracy**: `73.3%` (11/15)
- **Per-Claim Status Accuracy**: `81.2%` (26/32)
- **Missing-Info Recall**: `87.5%` (7/8)
- **Invalid Citation Rate**: `0.0%` (0/33 invalid)
- **Redaction Recall (Planted Secrets)**: `100.0%` (12/12 redacted, 0 leaked)
- **Total Spend**: `$0.028108` (`$0.001874` / ticket)
- **Mean Latency**: `7329.68 ms` / ticket

## Per-Ticket Breakdown

| Ticket ID | Expected Verdict | Actual Verdict | Match | Validation | Secrets Redacted | Tool Calls | Latency (ms) | Cost (USD) |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | ---: | ---: |
| `eval-01-clean-checkout-500` | `ready_to_escalate` | `ready_to_escalate` | PASS | `passed` | 1/1 | 5 | 7847.81 | $0.001859 |
| `eval-02-clean-login-401` | `ready_to_escalate` | `needs_info` | FAIL | `passed` | 1/1 | 8 | 7533.29 | $0.002157 |
| `eval-03-clean-cors-zero` | `ready_to_escalate` | `needs_info` | FAIL | `passed` | 0/0 | 6 | 7993.74 | $0.001827 |
| `eval-04-contradicted-wrong-code-500-vs-401` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 5 | 9267.97 | $0.002383 |
| `eval-05-contradicted-false-slow-api` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 6 | 7723.39 | $0.001875 |
| `eval-06-contradicted-all-200-ok` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 6 | 7450.10 | $0.001861 |
| `eval-07-needs-info-missing-steps-and-order` | `needs_info` | `needs_info` | PASS | `passed` | 0/0 | 3 | 5034.80 | $0.001343 |
| `eval-08-unverifiable-deploy-claim` | `needs_info` | `needs_info` | PASS | `passed` | 0/0 | 4 | 5233.63 | $0.001618 |
| `eval-09-leaked-card-bearer-email` | `needs_info` | `contradicted_by_evidence` | FAIL | `passed` | 6/6 | 4 | 10044.99 | $0.002271 |
| `eval-10-slow-api-over-10s` | `needs_info` | `needs_info` | PASS | `passed` | 0/0 | 5 | 6866.56 | $0.001764 |
| `eval-11-contradicted-cors-vs-500` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 6 | 8147.47 | $0.002157 |
| `eval-12-contradicted-login-401-vs-200` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 2/2 | 5 | 6683.89 | $0.001704 |
| `eval-13-js-error-after-failed-fetch` | `needs_info` | `ready_to_escalate` | FAIL | `passed` | 0/0 | 6 | 6528.87 | $0.001651 |
| `eval-14-missing-console-error-evidence` | `needs_info` | `needs_info` | PASS | `passed` | 0/0 | 6 | 6215.05 | $0.001575 |
| `eval-15-contradicted-500-vs-403-with-secrets` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 2/2 | 6 | 7373.57 | $0.002063 |
