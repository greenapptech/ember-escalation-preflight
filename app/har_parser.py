"""HAR 1.2 Parser for Escalation Preflight.

Normalizes HAR 1.2 JSON into redacted Evidence records ("R0000".."Rnnnn") and
console messages ("C0000".."Cnnnn"). Tolerates malformed entries, base64 bodies,
status-0 network failures, and large files. Never sends unredacted data downstream.
"""
from __future__ import annotations

import base64
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from app.redactor import TicketRedactor
from app.schemas import Evidence, HeaderPair

TEXT_MIME_PREFIXES = (
    "text/",
    "application/json",
    "application/javascript",
    "application/xml",
    "application/xhtml+xml",
    "application/x-www-form-urlencoded",
    "application/graphql",
    "application/problem+json",
)

BODY_EXCERPT_LIMIT = 2000


def _is_text_mime(mime_type: str) -> bool:
    if not mime_type:
        return True
    lower = mime_type.lower().strip()
    return any(lower.startswith(prefix) for prefix in TEXT_MIME_PREFIXES) or "+json" in lower or "+xml" in lower


def _decode_body(text: str | None, encoding: str | None, mime_type: str) -> str:
    if not text:
        return ""
    if not _is_text_mime(mime_type):
        return f"[binary body omitted: {mime_type}]"
    if encoding and encoding.lower() == "base64":
        try:
            decoded_bytes = base64.b64decode(text, validate=False)
            return decoded_bytes.decode("utf-8", errors="replace")
        except Exception:
            return ""
    return str(text)


@dataclass
class ParseHarResult:
    entries: list[Evidence] = field(default_factory=list)
    console_entries: list[Evidence] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def parse_har(
    har_input: str | bytes | dict[str, Any] | Path,
    redactor: TicketRedactor,
    sidecar_console: list[dict[str, Any]] | str | Path | None = None,
) -> ParseHarResult:
    """Parse HAR 1.2 data and redact all headers, URLs, and body excerpts."""
    result = ParseHarResult()

    if isinstance(har_input, Path):
        if sidecar_console is None and (har_input.parent / "console.json").exists():
            sidecar_console = har_input.parent / "console.json"
        try:
            har_input = har_input.read_text(encoding="utf-8")
        except Exception as exc:
            result.warnings.append(f"Failed to read HAR file: {exc}")
            return result

    if isinstance(sidecar_console, Path):
        try:
            sidecar_console = json.loads(sidecar_console.read_text(encoding="utf-8"))
        except Exception as exc:
            result.warnings.append(f"Failed to read console.json sidecar: {exc}")
            sidecar_console = None
    elif isinstance(sidecar_console, str):
        try:
            sidecar_console = json.loads(sidecar_console)
        except Exception as exc:
            result.warnings.append(f"Failed to parse console.json sidecar string: {exc}")
            sidecar_console = None

    if isinstance(har_input, (str, bytes)):
        try:
            data = json.loads(har_input)
        except Exception as exc:
            result.warnings.append(f"Failed to parse HAR JSON: {exc}")
            return result
    elif isinstance(har_input, dict):
        data = har_input
    else:
        result.warnings.append("Invalid HAR input type")
        return result

    log_obj = data.get("log") if isinstance(data, dict) else None
    if not isinstance(log_obj, dict):
        result.warnings.append("Missing or invalid 'log' root key in HAR")
        return result

    raw_entries = log_obj.get("entries")
    if not isinstance(raw_entries, list):
        result.warnings.append("Missing or invalid 'log.entries' list in HAR")
        raw_entries = []

    raw_console: list[dict[str, Any]] = []
    if isinstance(log_obj.get("_console"), list):
        raw_console.extend(c for c in log_obj["_console"] if isinstance(c, dict))

    req_idx = 0
    for idx, entry in enumerate(raw_entries):
        if not isinstance(entry, dict):
            result.warnings.append(f"Skipped non-object entry at index {idx}")
            continue
        try:
            req = entry.get("request")
            resp = entry.get("response")
            if not isinstance(req, dict) or not isinstance(resp, dict):
                result.warnings.append(f"Skipped entry {idx}: missing request or response object")
                continue

            started_at = str(entry.get("startedDateTime") or "")
            method = str(req.get("method") or "GET").upper()
            raw_url = str(req.get("url") or "")
            if not raw_url:
                result.warnings.append(f"Skipped entry {idx}: missing request.url")
                continue

            redacted_url = redactor.redact_url(raw_url)
            parsed_url = urlsplit(redacted_url)
            host = parsed_url.netloc or ""
            path = parsed_url.path or "/"
            if parsed_url.query:
                path = f"{path}?{parsed_url.query}"

            raw_status = resp.get("status", 0)
            try:
                status = int(raw_status) if raw_status is not None else 0
                if status < -1:
                    status = -1
            except (ValueError, TypeError):
                status = 0

            status_text = str(resp.get("statusText") or "")
            raw_failure = resp.get("_failureText") or entry.get("_failureText") or ""
            failure_text = redactor.redact_text(str(raw_failure)) if raw_failure else ""
            raw_time = entry.get("time", 0.0)
            try:
                time_ms = float(raw_time) if raw_time is not None else 0.0
            except (ValueError, TypeError):
                time_ms = 0.0

            page_ref = str(entry.get("pageref") or "")

            # Headers
            req_headers: list[HeaderPair] = []
            for h in req.get("headers") or []:
                if isinstance(h, dict) and "name" in h:
                    h_name = str(h.get("name") or "")
                    h_val = str(h.get("value") or "")
                    req_headers.append(HeaderPair(name=h_name, value=redactor.redact_header(h_name, h_val)))

            resp_headers: list[HeaderPair] = []
            for h in resp.get("headers") or []:
                if isinstance(h, dict) and "name" in h:
                    h_name = str(h.get("name") or "")
                    h_val = str(h.get("value") or "")
                    resp_headers.append(HeaderPair(name=h_name, value=redactor.redact_header(h_name, h_val)))

            # Request body
            post_data = req.get("postData") if isinstance(req.get("postData"), dict) else {}
            req_mime = str(post_data.get("mimeType") or "")
            raw_req_body = _decode_body(post_data.get("text"), post_data.get("encoding"), req_mime)
            redacted_req_body = redactor.redact_text(raw_req_body)[:BODY_EXCERPT_LIMIT]

            # Response body
            content = resp.get("content") if isinstance(resp.get("content"), dict) else {}
            resp_mime = str(content.get("mimeType") or "")
            raw_resp_body = _decode_body(content.get("text"), content.get("encoding"), resp_mime)
            redacted_resp_body = redactor.redact_text(raw_resp_body)[:BODY_EXCERPT_LIMIT]

            ev = Evidence(
                evidence_id=f"R{req_idx:04d}",
                kind="request",
                started_at=started_at,
                method=method,
                url=redacted_url,
                host=host,
                path=path,
                status=status,
                status_text=status_text,
                time_ms=round(time_ms, 2),
                mime_type=resp_mime or req_mime,
                request_headers=req_headers,
                response_headers=resp_headers,
                request_body_excerpt=redacted_req_body,
                response_body_excerpt=redacted_resp_body,
                page_ref=page_ref,
                failure_text=failure_text,
            )
            result.entries.append(ev)
            req_idx += 1

            # Check entry-level _console or _webSocketMessages
            if isinstance(entry.get("_console"), list):
                for c_item in entry["_console"]:
                    if isinstance(c_item, dict):
                        raw_console.append(c_item)
            if isinstance(entry.get("_webSocketMessages"), list):
                for ws in entry["_webSocketMessages"]:
                    if isinstance(ws, dict) and ws.get("type") == "error":
                        raw_console.append({
                            "timestamp": ws.get("time", started_at),
                            "level": "error",
                            "message": f"WebSocket error: {ws.get('data', '')}",
                            "pageref": page_ref,
                        })
        except Exception as exc:
            result.warnings.append(f"Skipped malformed entry {idx}: {exc}")

    if sidecar_console:
        for item in sidecar_console:
            if isinstance(item, dict):
                raw_console.append(item)

    for c_idx, c_obj in enumerate(raw_console):
        c_time = str(c_obj.get("timestamp") or c_obj.get("startedDateTime") or "")
        c_level = str(c_obj.get("level") or c_obj.get("type") or "error").lower()
        c_msg_raw = str(c_obj.get("text") or c_obj.get("message") or "")
        c_msg = redactor.redact_text(c_msg_raw)[:BODY_EXCERPT_LIMIT]
        c_url = redactor.redact_url(str(c_obj.get("url") or ""))
        c_page = str(c_obj.get("pageref") or c_obj.get("page_ref") or "")
        result.console_entries.append(
            Evidence(
                evidence_id=f"C{c_idx:04d}",
                kind="console",
                started_at=c_time,
                url=c_url,
                page_ref=c_page,
                console_level=c_level,
                console_message=c_msg,
                console_url=c_url,
            )
        )

    return result
