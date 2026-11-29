"""Schemas and data models for Escalation Preflight.

Provides strict JSON-schema generation for response_format with type='json_schema',
compatible with both Pydantic v2 and stdlib execution.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any


class ClaimStatus(str, Enum):
    supported = "supported"
    unsupported = "unsupported"
    contradicted = "contradicted"
    unverifiable = "unverifiable"


class Verdict(str, Enum):
    ready = "ready_to_escalate"
    needs_info = "needs_info"
    contradicted = "contradicted_by_evidence"


@dataclass
class HeaderPair:
    name: str
    value: str

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "value": self.value}


@dataclass
class Evidence:
    evidence_id: str  # "R0000" or "C0000"
    kind: str  # "request" or "console"
    started_at: str
    method: str = ""
    url: str = ""
    host: str = ""
    path: str = ""
    status: int = 0
    status_text: str = ""
    time_ms: float = 0.0
    mime_type: str = ""
    request_headers: list[HeaderPair] = field(default_factory=list)
    response_headers: list[HeaderPair] = field(default_factory=list)
    request_body_excerpt: str = ""
    response_body_excerpt: str = ""
    page_ref: str = ""
    failure_text: str = ""
    console_level: str = ""
    console_message: str = ""
    console_url: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "evidence_id": self.evidence_id,
            "kind": self.kind,
            "started_at": self.started_at,
            "method": self.method,
            "url": self.url,
            "host": self.host,
            "path": self.path,
            "status": self.status,
            "status_text": self.status_text,
            "time_ms": self.time_ms,
            "mime_type": self.mime_type,
            "request_headers": [h.to_dict() for h in self.request_headers],
            "response_headers": [h.to_dict() for h in self.response_headers],
            "request_body_excerpt": self.request_body_excerpt,
            "response_body_excerpt": self.response_body_excerpt,
            "page_ref": self.page_ref,
            "_failureText": self.failure_text,
            "console_level": self.console_level,
            "console_message": self.console_message,
            "console_url": self.console_url,
        }


@dataclass
class Claim:
    claim_id: str  # "K1", "K2", ...
    quote: str  # exact substring of the redacted ticket text
    status: ClaimStatus
    evidence_ids: list[str]
    reasoning: str  # <= 300 chars

    def __post_init__(self) -> None:
        if isinstance(self.status, str):
            self.status = ClaimStatus(self.status)
        if len(self.reasoning) > 300:
            self.reasoning = self.reasoning[:300]

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "quote": self.quote,
            "status": self.status.value if isinstance(self.status, ClaimStatus) else str(self.status),
            "evidence_ids": list(self.evidence_ids),
            "reasoning": self.reasoning,
        }


@dataclass
class MissingInfo:
    field: str  # e.g. "browser_version", "order_id", "repro_steps"
    why_needed: str

    def to_dict(self) -> dict[str, str]:
        return {"field": self.field, "why_needed": self.why_needed}


@dataclass
class PreflightResult:
    verdict: Verdict
    claims: list[Claim]
    missing_info: list[MissingInfo]
    engineer_summary: str  # <= 600 chars, facts only, cites evidence IDs inline
    customer_reply: str  # plain language, asks ONLY for missing_info items, no jargon

    def __post_init__(self) -> None:
        if isinstance(self.verdict, str):
            self.verdict = Verdict(self.verdict)
        self.claims = [
            c if isinstance(c, Claim) else Claim(**c) for c in self.claims
        ]
        self.missing_info = [
            m if isinstance(m, MissingInfo) else MissingInfo(**m)
            for m in self.missing_info
        ]
        if len(self.engineer_summary) > 600:
            self.engineer_summary = self.engineer_summary[:600]

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict.value if isinstance(self.verdict, Verdict) else str(self.verdict),
            "claims": [c.to_dict() for c in self.claims],
            "missing_info": [m.to_dict() for m in self.missing_info],
            "engineer_summary": self.engineer_summary,
            "customer_reply": self.customer_reply,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PreflightResult:
        return cls(
            verdict=Verdict(data["verdict"]),
            claims=[Claim(**c) for c in data.get("claims", [])],
            missing_info=[MissingInfo(**m) for m in data.get("missing_info", [])],
            engineer_summary=data.get("engineer_summary", ""),
            customer_reply=data.get("customer_reply", ""),
        )

    @classmethod
    def model_json_schema(cls) -> dict[str, Any]:
        """Generate strict JSON schema compatible with OpenAI/Meta Model API response_format."""
        return {
            "type": "object",
            "additionalProperties": False,
            "required": [
                "verdict",
                "claims",
                "missing_info",
                "engineer_summary",
                "customer_reply",
            ],
            "properties": {
                "verdict": {
                    "type": "string",
                    "enum": [v.value for v in Verdict],
                    "description": "Overall escalation triage verdict based strictly on retrieved evidence.",
                },
                "claims": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": [
                            "claim_id",
                            "quote",
                            "status",
                            "evidence_ids",
                            "reasoning",
                        ],
                        "properties": {
                            "claim_id": {
                                "type": "string",
                                "description": "Sequential identifier K1, K2, K3...",
                            },
                            "quote": {
                                "type": "string",
                                "description": "Exact verbatim substring from the redacted ticket text.",
                            },
                            "status": {
                                "type": "string",
                                "enum": [s.value for s in ClaimStatus],
                            },
                            "evidence_ids": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Evidence IDs (e.g. R0001, C0000) retrieved via tools.",
                            },
                            "reasoning": {
                                "type": "string",
                                "description": "Concise factual justification <= 300 characters.",
                            },
                        },
                    },
                },
                "missing_info": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["field", "why_needed"],
                        "properties": {
                            "field": {
                                "type": "string",
                                "description": "Identifier like browser_version, order_id, repro_steps",
                            },
                            "why_needed": {
                                "type": "string",
                                "description": "Why engineering requires this field to reproduce.",
                            },
                        },
                    },
                },
                "engineer_summary": {
                    "type": "string",
                    "description": "Factual summary <= 600 chars citing evidence IDs inline.",
                },
                "customer_reply": {
                    "type": "string",
                    "description": "Plain-language reply asking only for missing_info items; no redacted placeholders, URLs, or evidence IDs.",
                },
            },
        }

    @classmethod
    def response_format_payload(cls) -> dict[str, Any]:
        return {
            "type": "json_schema",
            "json_schema": {
                "name": "preflight_result",
                "strict": True,
                "schema": cls.model_json_schema(),
            },
        }
