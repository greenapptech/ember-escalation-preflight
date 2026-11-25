"""Citation, quote, verdict consistency, and customer reply validator for Escalation Preflight."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.evidence_store import EvidenceStore
from app.schemas import ClaimStatus, PreflightResult, Verdict

URL_IN_REPLY_RE = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
EVIDENCE_ID_IN_REPLY_RE = re.compile(r"\b[RC]\d{4}\b")


def _normalize_ws(text: str) -> str:
    return " ".join(text.split())


@dataclass
class ValidationReport:
    passed: bool
    errors: list[str] = field(default_factory=list)


def validate_preflight_result(
    result: PreflightResult,
    store: EvidenceStore,
    retrieved_evidence_ids: set[str],
) -> ValidationReport:
    """Deterministically verify every evidence ID, verbatim quote, verdict rule, and reply cleanliness."""
    errors: list[str] = []
    norm_ticket = _normalize_ws(store.redacted_ticket_text)

    if not result.claims:
        errors.append("PreflightResult must contain at least one extracted claim in 'claims'.")

    has_contradicted = False
    for claim in result.claims:
        # 1. Exact substring quote check (whitespace-normalized)
        norm_quote = _normalize_ws(claim.quote)
        if not norm_quote:
            errors.append(f"Claim {claim.claim_id} has an empty quote.")
        elif norm_quote not in norm_ticket:
            errors.append(
                f"Claim {claim.claim_id} quote '{claim.quote}' is not an exact substring of the redacted ticket text."
            )

        # 2. Evidence ID existence & retrieval check
        for eid in claim.evidence_ids:
            if not store.exists(eid):
                errors.append(f"Claim {claim.claim_id} cites non-existent evidence_id '{eid}'.")
            elif eid not in retrieved_evidence_ids:
                errors.append(
                    f"Claim {claim.claim_id} cites evidence_id '{eid}' which was never retrieved in any tool result during this run."
                )

        # 3. Supported and contradicted claims must cite at least one evidence ID
        if claim.status in (ClaimStatus.supported, ClaimStatus.contradicted):
            if not claim.evidence_ids:
                errors.append(
                    f"Claim {claim.claim_id} has status '{claim.status.value}' but cites no evidence_ids."
                )

        if claim.status == ClaimStatus.contradicted:
            has_contradicted = True

    # 4. Verdict consistency rules
    if has_contradicted and result.verdict != Verdict.contradicted:
        errors.append(
            f"At least one claim is 'contradicted', so verdict MUST be '{Verdict.contradicted.value}', got '{result.verdict.value}'."
        )
    elif not has_contradicted and len(result.missing_info) > 0 and result.verdict != Verdict.needs_info:
        errors.append(
            f"No claims are contradicted and missing_info is non-empty, so verdict MUST be '{Verdict.needs_info.value}', got '{result.verdict.value}'."
        )
    elif not has_contradicted and len(result.missing_info) == 0 and result.verdict != Verdict.ready:
        errors.append(
            f"No claims are contradicted and missing_info is empty, so verdict MUST be '{Verdict.ready.value}', got '{result.verdict.value}'."
        )

    # 5. Customer reply hygiene
    reply = result.customer_reply or ""
    if "[REDACTED" in reply:
        errors.append("customer_reply must not contain '[REDACTED' placeholders.")
    if EVIDENCE_ID_IN_REPLY_RE.search(reply):
        errors.append("customer_reply must not contain internal evidence IDs (e.g. R0001, C0000).")
    if URL_IN_REPLY_RE.search(reply):
        errors.append("customer_reply must not contain raw URLs.")

    return ValidationReport(passed=(len(errors) == 0), errors=errors)
