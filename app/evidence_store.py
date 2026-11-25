"""In-memory indexed EvidenceStore per ticket."""
from __future__ import annotations

from typing import Any

from app.har_parser import ParseHarResult
from app.schemas import Evidence


class EvidenceStore:
    """Holds redacted network requests and console entries for a single ticket inspection."""

    def __init__(
        self,
        redacted_ticket_text: str,
        parse_result: ParseHarResult,
        redaction_counts: dict[str, int] | None = None,
    ) -> None:
        self.redacted_ticket_text = redacted_ticket_text
        self.requests: list[Evidence] = list(parse_result.entries)
        self.console_entries: list[Evidence] = list(parse_result.console_entries)
        self.warnings: list[str] = list(parse_result.warnings)
        self.redaction_counts: dict[str, int] = dict(redaction_counts or {})

        self._by_id: dict[str, Evidence] = {}
        for r in self.requests:
            self._by_id[r.evidence_id] = r
        for c in self.console_entries:
            self._by_id[c.evidence_id] = c

    def get(self, evidence_id: str) -> Evidence | None:
        return self._by_id.get(evidence_id)

    def exists(self, evidence_id: str) -> bool:
        return evidence_id in self._by_id

    def all_evidence_ids(self) -> list[str]:
        return list(self._by_id.keys())

    def all_events_sorted(self) -> list[Evidence]:
        combined = self.requests + self.console_entries
        return sorted(combined, key=lambda e: (e.started_at or "", e.evidence_id))
