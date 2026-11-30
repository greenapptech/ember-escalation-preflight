# Escalation Preflight — Evaluation Report

- **Model**: `muse-ember-1.0` (`MOCK_LLM=0`)
- **Tickets Evaluated**: `10`
- **Strict Verdict Accuracy**: `80.0%` (8/10)
- **Lenient Verdict Accuracy**: `90.0%` (9/10)
- **Per-Claim Status Accuracy**: `87.1%` (27/31)
- **Missing-Info Recall**: `n/a` (0 expected in dataset)
- **Invalid Citation Rate**: `0.0%` (0/85 invalid)
- **Redaction Recall (Planted Secrets)**: `100.0%` (4/4 redacted, 0 leaked)
- **Total Spend**: `$0.026692` (`$0.002669` / ticket)
- **Mean Latency**: `8979.66 ms` / ticket

## Per-Ticket Breakdown

| Ticket ID | Expected Verdict | Actual Verdict | Match | Validation | Secrets Redacted | Tool Calls | Latency (ms) | Cost (USD) |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | ---: | ---: |
| `T01` | `ready_to_escalate` | `ready_to_escalate` | PASS | `passed` | 0/0 | 11 | 11850.40 | $0.002851 |
| `T02` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 6 | 8251.36 | $0.002334 |
| `T03` | `ready_to_escalate` | `contradicted_by_evidence` | FAIL | `passed` | 0/0 | 6 | 9132.81 | $0.002653 |
| `T04` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 7 | 8500.18 | $0.002452 |
| `T05` | `ready_to_escalate` | `ready_to_escalate` | PASS | `passed` | 0/0 | 10 | 13570.38 | $0.004510 |
| `T06` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 6 | 7520.05 | $0.002360 |
| `T07` | `ready_to_escalate` | `needs_info` | FAIL | `passed` | 0/0 | 5 | 6063.99 | $0.001869 |
| `T08` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 5 | 8141.59 | $0.002350 |
| `T09` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 5 | 8366.42 | $0.002388 |
| `T10` | `ready_to_escalate` | `ready_to_escalate` | PASS | `passed` | 4/4 | 9 | 8399.37 | $0.002925 |
