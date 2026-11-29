"""Citation, quote, verdict consistency, status-code relevance, and customer reply validator."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from app.evidence_store import EvidenceStore
from app.schemas import ClaimStatus, PreflightResult, Verdict

URL_IN_REPLY_RE = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
EVIDENCE_ID_IN_REPLY_RE = re.compile(r"\b[RC]\d{4}\b")
CLAIMED_HTTP_STATUS_RE = re.compile(r"\b(400|401|403|404|409|422|429|500|502|503|504)\b")

QUOTE_TRANSLATION = str.maketrans({
    "\u2018": "'",
    "\u2019": "'",
    "\u201a": "'",
    "\u201b": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u201e": '"',
    "\u201f": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u00a0": " ",
})


def _normalize_ws(text: str) -> str:
    return " ".join(text.translate(QUOTE_TRANSLATION).split())


@dataclass
class ValidationReport:
    passed: bool
    errors: list[str] = field(default_factory=list)


def validate_preflight_result(
    result: PreflightResult,
    store: EvidenceStore,
    retrieved_evidence_ids: set[str],
) -> ValidationReport:
    """Deterministically verify every evidence ID, verbatim quote, status relevance, verdict rule, and reply cleanliness."""
    errors: list[str] = []
    norm_ticket = _normalize_ws(store.redacted_ticket_text)

    if not result.claims:
        errors.append("PreflightResult must contain at least one extracted claim in 'claims'.")

    has_contradicted = False
    for claim in result.claims:
        # 1. Exact substring quote check (curly-quote and whitespace-normalized)
        norm_quote = _normalize_ws(claim.quote)
        if not norm_quote:
            errors.append(f"Claim {claim.claim_id} has an empty quote.")
        elif norm_quote not in norm_ticket:
            errors.append(
                f"Claim {claim.claim_id} quote '{claim.quote}' is not an exact substring of the redacted ticket text."
            )

        # 2. Evidence ID existence & retrieval check
        cited_requests = []
        for eid in claim.evidence_ids:
            if not store.exists(eid):
                errors.append(f"Claim {claim.claim_id} cites non-existent evidence_id '{eid}'.")
            else:
                ev = store.get(eid)
                if ev is not None and ev.kind == "request":
                    cited_requests.append(ev)
                if eid not in retrieved_evidence_ids:
                    errors.append(
                        f"Claim {claim.claim_id} cites evidence_id '{eid}' which was never retrieved in any tool result during this run."
                    )

        # 3. Supported and contradicted claims must cite at least one evidence ID
        if claim.status in (ClaimStatus.supported, ClaimStatus.contradicted):
            if not claim.evidence_ids:
                errors.append(
                    f"Claim {claim.claim_id} has status '{claim.status.value}' but cites no evidence_ids."
                )

        # 4. Status-code relevance check: if a claim is marked 'supported' and explicitly claims an HTTP error code,
        # at least one cited request evidence entry must match that HTTP status code.
        if claim.status == ClaimStatus.supported and cited_requests:
            quote_without_placeholders = re.sub(r"\[REDACTED:[^\]]+\]", "", claim.quote)
            claimed_codes = {int(code) for code in CLAIMED_HTTP_STATUS_RE.findall(quote_without_placeholders)}
            if claimed_codes:
                actual_codes = {r.status for r in cited_requests}
                if not (claimed_codes & actual_codes):
                    errors.append(
                        f"Claim {claim.claim_id} is marked 'supported' and claims HTTP status {sorted(claimed_codes)}, "
                        f"but cited request evidence shows HTTP status {sorted(actual_codes)} (mark as 'contradicted' if the log shows a different status)."
                    )

        if claim.status == ClaimStatus.contradicted:
            has_contradicted = True

    # 5. Verdict consistency rules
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

    # 6. Customer reply hygiene
    reply = result.customer_reply or ""
    if "[REDACTED" in reply:
        errors.append("customer_reply must not contain '[REDACTED' placeholders.")
    if EVIDENCE_ID_IN_REPLY_RE.search(reply):
        errors.append("customer_reply must not contain internal evidence IDs (e.g. R0001, C0000).")
    if URL_IN_REPLY_RE.search(reply):
        errors.append("customer_reply must not contain raw URLs.")

    return ValidationReport(passed=(len(errors) == 0), errors=errors)
