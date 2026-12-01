# Escalation Preflight — Evaluation Report

- **Model**: `muse-ember-1.0` (`MOCK_LLM=0`)
- **Tickets Evaluated**: `10`
- **Strict Verdict Accuracy**: `70.0%` (7/10)
- **Lenient Verdict Accuracy**: `90.0%` (9/10)
- **Per-Claim Status Accuracy**: `77.4%` (24/31)
- **Missing-Info Recall**: `n/a` (0 expected in dataset)
- **Invalid Citation Rate**: `0.0%` (0/89 invalid)
- **Redaction Recall (Planted Secrets)**: `100.0%` (4/4 redacted, 0 leaked)
- **Total Spend**: `$0.027261` (`$0.002726` / ticket)
- **Mean Latency**: `9918.74 ms` / ticket

## Per-Ticket Breakdown

| Ticket ID | Expected Verdict | Actual Verdict | Match | Validation | Secrets Redacted | Tool Calls | Latency (ms) | Cost (USD) |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | ---: | ---: |
| `T01` | `ready_to_escalate` | `ready_to_escalate` | PASS | `passed` | 0/0 | 8 | 12703.48 | $0.003090 |
| `T02` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 6 | 9809.02 | $0.002680 |
| `T03` | `ready_to_escalate` | `contradicted_by_evidence` | FAIL | `passed` | 0/0 | 6 | 9486.67 | $0.002468 |
| `T04` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 7 | 8779.56 | $0.002464 |
| `T05` | `ready_to_escalate` | `ready_to_escalate` | PASS | `passed` | 0/0 | 12 | 14634.84 | $0.004548 |
| `T06` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 6 | 8893.01 | $0.002434 |
| `T07` | `ready_to_escalate` | `needs_info` | FAIL | `passed` | 0/0 | 5 | 7391.25 | $0.002067 |
| `T08` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 5 | 8733.99 | $0.002369 |
| `T09` | `contradicted_by_evidence` | `needs_info` | FAIL | `passed` | 0/0 | 5 | 9194.11 | $0.002472 |
| `T10` | `ready_to_escalate` | `ready_to_escalate` | PASS | `passed` | 4/4 | 7 | 9561.51 | $0.002669 |
