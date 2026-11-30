# Escalation Preflight — Evaluation Report

- **Model**: `muse-ember-1.0` (`MOCK_LLM=1`)
- **Tickets Evaluated**: `10`
- **Strict Verdict Accuracy**: `10.0%` (1/10)
- **Lenient Verdict Accuracy**: `60.0%` (6/10)
- **Per-Claim Status Accuracy**: `45.2%` (14/31)
- **Missing-Info Recall**: `n/a` (0 expected in dataset)
- **Invalid Citation Rate**: `0.0%` (0/12 invalid)
- **Redaction Recall (Planted Secrets)**: `100.0%` (4/4 redacted, 0 leaked)
- **Total Spend**: `$0.000000` (`$0.000000` / ticket)
- **Mean Latency**: `72.85 ms` / ticket

## Per-Ticket Breakdown

| Ticket ID | Expected Verdict | Actual Verdict | Match | Validation | Secrets Redacted | Tool Calls | Latency (ms) | Cost (USD) |
| :--- | :--- | :--- | :---: | :---: | :---: | :---: | ---: | ---: |
| `T01` | `ready_to_escalate` | `needs_info` | FAIL | `passed` | 0/0 | 8 | 65.46 | $0.000000 |
| `T02` | `contradicted_by_evidence` | `contradicted_by_evidence` | PASS | `passed` | 0/0 | 8 | 51.40 | $0.000000 |
| `T03` | `ready_to_escalate` | `needs_info` | FAIL | `passed` | 0/0 | 8 | 84.67 | $0.000000 |
| `T04` | `contradicted_by_evidence` | `needs_info` | FAIL | `passed` | 0/0 | 8 | 70.07 | $0.000000 |
| `T05` | `ready_to_escalate` | `needs_info` | FAIL | `passed` | 0/0 | 8 | 81.52 | $0.000000 |
| `T06` | `contradicted_by_evidence` | `needs_info` | FAIL | `passed` | 0/0 | 8 | 72.82 | $0.000000 |
| `T07` | `ready_to_escalate` | `needs_info` | FAIL | `passed` | 0/0 | 8 | 74.33 | $0.000000 |
| `T08` | `contradicted_by_evidence` | `needs_info` | FAIL | `passed` | 0/0 | 8 | 77.57 | $0.000000 |
| `T09` | `contradicted_by_evidence` | `needs_info` | FAIL | `passed` | 0/0 | 8 | 77.04 | $0.000000 |
| `T10` | `ready_to_escalate` | `needs_info` | FAIL | `passed` | 4/4 | 8 | 73.58 | $0.000000 |
