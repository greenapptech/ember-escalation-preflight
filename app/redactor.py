"""Deterministic secret and PII redactor for Escalation Preflight.

Redacts headers, query strings, request/response bodies, and ticket text before
any data reaches the EvidenceStore or the model. Maintains consistent typed
placeholders (e.g. [REDACTED:BEARER_TOKEN#1]) within a ticket session.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SENSITIVE_HEADER_NAMES = {
    "authorization": "AUTH_HEADER",
    "proxy-authorization": "AUTH_HEADER",
    "cookie": "COOKIE",
    "set-cookie": "SET_COOKIE",
    "x-api-key": "API_KEY",
    "x-auth-token": "API_KEY",
    "x-csrf-token": "API_KEY",
}

# Three-part JWT base64url pattern: eyJ... . eyJ... . sig
JWT_RE = re.compile(
    r"\beyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\b"
)

# Bearer token in free text / headers (strips trailing punctuation like '.' or ',')
BEARER_RE = re.compile(
    r"(?i)\bBearer\s+([A-Za-z0-9_\-\.~+/]{12,}=*)(?<![\.,;])"
)

# AWS Access Key ID
AWS_KEY_RE = re.compile(r"\b(AKIA[0-9A-Z]{16})\b")

# Generic secret key-value in JSON ("password":"val"), form data, or query string (api_key=val)
GENERIC_KV_RE = re.compile(
    r"""(?i)\b(api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|secret[_-]?key|password|passwd|pwd|token|secret)(["']?\s*[:=]\s*["']?)([^\s"',;&}\]]{4,})(["']?)"""
)

# Email address
EMAIL_RE = re.compile(
    r"\b([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,24})\b"
)

# US phone numbers: e.g. (415) 555-2671, 415-555-2671, +1-415-555-2671, +1 415 555 2671
US_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+1[\s\-.]?)?(?:\(\d{3}\)|\d{3})[\s\-.]\d{3}[\s\-.]\d{4}(?!\d)"
)

# Candidate card numbers: 13 to 19 digits, optionally separated by single spaces or hyphens
CARD_CANDIDATE_RE = re.compile(
    r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)"
)


def is_luhn_valid(number_str: str) -> bool:
    """Validate a string of digits (13-19 digits) using the Luhn checksum algorithm."""
    digits = [int(ch) for ch in number_str if ch.isdigit()]
    if not (13 <= len(digits) <= 19):
        return False
    # Reject trivial all-zero strings
    if all(d == 0 for d in digits):
        return False
    total = 0
    reverse_digits = digits[::-1]
    for idx, d in enumerate(reverse_digits):
        if idx % 2 == 1:
            doubled = d * 2
            total += doubled - 9 if doubled > 9 else doubled
        else:
            total += d
    return total % 10 == 0


class TicketRedactor:
    """Session-scoped deterministic redactor keeping consistent placeholders per ticket."""

    def __init__(self) -> None:
        self._value_to_placeholder: dict[tuple[str, str], str] = {}
        self._type_counters: dict[str, int] = {}
        self._redaction_counts: dict[str, int] = {}

    @property
    def redaction_counts(self) -> dict[str, int]:
        return dict(self._redaction_counts)

    def _get_placeholder(self, secret_type: str, raw_value: str) -> str:
        normalized = raw_value.strip()
        if not normalized:
            return raw_value
        # Never double-redact an already redacted token
        if normalized.startswith("[REDACTED:") and normalized.endswith("]"):
            return normalized

        key = (secret_type, normalized)
        if key not in self._value_to_placeholder:
            next_idx = self._type_counters.get(secret_type, 0) + 1
            self._type_counters[secret_type] = next_idx
            self._value_to_placeholder[key] = f"[REDACTED:{secret_type}#{next_idx}]"

        self._redaction_counts[secret_type] = self._redaction_counts.get(secret_type, 0) + 1
        return self._value_to_placeholder[key]

    def redact_header(self, name: str, value: str) -> str:
        lower_name = name.strip().lower()
        if lower_name in ("authorization", "proxy-authorization"):
            m = BEARER_RE.search(value)
            if m:
                token_val = m.group(1)
                if JWT_RE.fullmatch(token_val):
                    ph = self._get_placeholder("JWT", token_val)
                else:
                    ph = self._get_placeholder("BEARER_TOKEN", token_val)
                return f"Bearer {ph}"
            return self._get_placeholder("AUTH_HEADER", value)
        if lower_name == "cookie":
            return self._get_placeholder("COOKIE", value)
        if lower_name == "set-cookie":
            return self._get_placeholder("SET_COOKIE", value)
        if lower_name in SENSITIVE_HEADER_NAMES:
            return self._get_placeholder(SENSITIVE_HEADER_NAMES[lower_name], value)
        return self.redact_text(value)

    def redact_url(self, url: str) -> str:
        if not url:
            return url
        try:
            parts = urlsplit(url)
            if not parts.query:
                return self.redact_text(url)
            q_pairs = parse_qsl(parts.query, keep_blank_values=True)
            redacted_pairs = []
            for k, v in q_pairs:
                if re.search(
                    r"(?i)^(api[_-]?key|access[_-]?token|auth[_-]?token|client[_-]?secret|secret[_-]?key|password|passwd|pwd|token|secret|key|sig|signature)$",
                    k,
                ):
                    redacted_pairs.append((k, self._get_placeholder("API_KEY", v)))
                else:
                    redacted_pairs.append((k, self.redact_text(v)))
            # Build query without percent-encoding square brackets in placeholders
            query_str = "&".join(f"{k}={v}" for k, v in redacted_pairs)
            rebuilt = urlunsplit((parts.scheme, parts.netloc, parts.path, query_str, parts.fragment))
            return self.redact_text(rebuilt)
        except Exception:
            return self.redact_text(url)

    def redact_text(self, text: str) -> str:
        if not text:
            return text

        # 1. JWTs first (since JWTs may appear inside Bearer headers or standalone)
        def _replace_jwt(match: re.Match[str]) -> str:
            return self._get_placeholder("JWT", match.group(0))

        text = JWT_RE.sub(_replace_jwt, text)

        # 2. Bearer tokens
        def _replace_bearer(match: re.Match[str]) -> str:
            token = match.group(1)
            if token.startswith("[REDACTED:"):
                return match.group(0)
            return f"Bearer {self._get_placeholder('BEARER_TOKEN', token)}"

        text = BEARER_RE.sub(_replace_bearer, text)

        # 3. AWS Access Keys
        def _replace_aws(match: re.Match[str]) -> str:
            return self._get_placeholder("AWS_KEY", match.group(1))

        text = AWS_KEY_RE.sub(_replace_aws, text)

        # 4. Generic key-value secrets (api_key, token, secret, password)
        def _replace_kv(match: re.Match[str]) -> str:
            key_name, sep, val, quote_end = match.group(1), match.group(2), match.group(3), match.group(4)
            if val.startswith("[REDACTED:"):
                return match.group(0)
            ph = self._get_placeholder("API_KEY", val)
            return f"{key_name}{sep}{ph}{quote_end}"

        text = GENERIC_KV_RE.sub(_replace_kv, text)

        # 5. Emails
        def _replace_email(match: re.Match[str]) -> str:
            return self._get_placeholder("EMAIL", match.group(1))

        text = EMAIL_RE.sub(_replace_email, text)

        # 6. Luhn-validated Card Numbers (run before phone numbers to avoid partial consumption)
        def _replace_card(match: re.Match[str]) -> str:
            candidate = match.group(0)
            digits_only = "".join(ch for ch in candidate if ch.isdigit())
            if is_luhn_valid(digits_only):
                return self._get_placeholder("CARD_NUMBER", digits_only)
            return candidate

        text = CARD_CANDIDATE_RE.sub(_replace_card, text)

        # 7. US Phone numbers
        def _replace_phone(match: re.Match[str]) -> str:
            return self._get_placeholder("PHONE", match.group(0))

        text = US_PHONE_RE.sub(_replace_phone, text)

        return text
