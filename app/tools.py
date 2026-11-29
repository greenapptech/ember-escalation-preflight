"""Developer-defined tools for Muse Ember agent investigation over EvidenceStore.

Implements the 6 required tools:
- list_failed_requests
- get_request
- search_entries
- get_timeline
- get_console_errors
- get_session_stats

Every tool validates arguments, never raises on bad inputs (returns {"error": "..."}),
and caps compact JSON output at ~1,500 tokens (~5,500 chars) with "truncated": true.
"""
from __future__ import annotations

import json
import re
from typing import Any

from app.evidence_store import EvidenceStore

MAX_TOOL_RESULT_CHARS = 5500  # ~1,400-1,500 tokens
VALID_SEARCH_FIELDS = {"url", "headers", "request_body", "response_body", "console"}
EVIDENCE_ID_RE = re.compile(r"\b([RC]\d{4})\b")


def _cap_tool_output(payload: dict[str, Any]) -> tuple[str, set[str]]:
    """Serialize compact JSON, truncating list results if needed, and extract returned evidence IDs."""
    raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False)
    all_ids = set(EVIDENCE_ID_RE.findall(raw))
    if len(raw) <= MAX_TOOL_RESULT_CHARS:
        return raw, all_ids

    # Truncate list fields gracefully if present
    truncated_payload = dict(payload)
    truncated_payload["truncated"] = True
    for list_key in ("requests", "matches", "events", "errors"):
        if isinstance(truncated_payload.get(list_key), list):
            items = list(truncated_payload[list_key])
            while len(items) > 1 and len(
                json.dumps({**truncated_payload, list_key: items}, separators=(",", ":"), ensure_ascii=False)
            ) > MAX_TOOL_RESULT_CHARS:
                items.pop()
            truncated_payload[list_key] = items

    # If a single request body is still too large, trim excerpts
    if "request" in truncated_payload and isinstance(truncated_payload["request"], dict):
        req_obj = dict(truncated_payload["request"])
        for bkey in ("request_body_excerpt", "response_body_excerpt"):
            if isinstance(req_obj.get(bkey), str) and len(req_obj[bkey]) > 800:
                req_obj[bkey] = req_obj[bkey][:800] + "...[truncated]"
        truncated_payload["request"] = req_obj

    final_raw = json.dumps(truncated_payload, separators=(",", ":"), ensure_ascii=False)
    if len(final_raw) > MAX_TOOL_RESULT_CHARS:
        final_raw = final_raw[: MAX_TOOL_RESULT_CHARS - 32] + ',"truncated":true}'
    ids = set(EVIDENCE_ID_RE.findall(final_raw)) or all_ids
    return final_raw, ids


def list_failed_requests(
    store: EvidenceStore,
    min_status: int = 400,
    include_status_zero: bool = True,
    limit: int = 20,
) -> dict[str, Any]:
    try:
        min_status = int(min_status)
        limit = max(1, min(int(limit), 100))
        include_status_zero = bool(include_status_zero)
    except (ValueError, TypeError) as exc:
        return {"error": f"Invalid arguments for list_failed_requests: {exc}"}

    matched = []
    for req in store.requests:
        is_failed = (req.status >= min_status) or (include_status_zero and req.status <= 0)
        if is_failed:
            item: dict[str, Any] = {
                "evidence_id": req.evidence_id,
                "method": req.method,
                "path": req.path,
                "status": req.status,
                "started_at": req.started_at,
                "time_ms": req.time_ms,
            }
            if req.failure_text:
                item["_failureText"] = req.failure_text
            matched.append(item)

    truncated = len(matched) > limit
    return {
        "requests": matched[:limit],
        "total_failed": len(matched),
        "truncated": truncated,
    }


def get_request(store: EvidenceStore, evidence_id: str) -> dict[str, Any]:
    if not evidence_id or not isinstance(evidence_id, str):
        return {"error": "evidence_id must be a non-empty string"}
    ev = store.get(evidence_id.strip())
    if ev is None:
        return {"error": f"Unknown evidence_id '{evidence_id}'. Use list_failed_requests, get_timeline, or search_entries first."}
    return {"request": ev.to_dict(), "truncated": False}


def search_entries(
    store: EvidenceStore,
    pattern: str,
    fields: list[str] | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    if not pattern or not isinstance(pattern, str):
        return {"error": "pattern must be a non-empty string"}
    try:
        limit = max(1, min(int(limit), 100))
    except (ValueError, TypeError):
        return {"error": "limit must be an integer"}

    if fields is None:
        search_fields = VALID_SEARCH_FIELDS
    else:
        if not isinstance(fields, list) or not fields:
            return {"error": "fields must be a non-empty list of valid field names"}
        invalid = set(fields) - VALID_SEARCH_FIELDS
        if invalid:
            return {"error": f"Unsupported search fields: {sorted(invalid)}. Allowed: {sorted(VALID_SEARCH_FIELDS)}"}
        search_fields = set(fields)

    needle = pattern.lower()
    matches: list[dict[str, Any]] = []

    def _extract_snippet(haystack: str) -> str:
        idx = haystack.lower().find(needle)
        if idx == -1:
            return haystack[:200]
        start = max(0, idx - 60)
        end = min(len(haystack), idx + len(pattern) + 140)
        return haystack[start:end][:200]

    for req in store.requests:
        if "url" in search_fields and needle in req.url.lower():
            matches.append({
                "evidence_id": req.evidence_id,
                "field": "url",
                "status": req.status,
                "snippet": _extract_snippet(req.url),
            })
        if "headers" in search_fields:
            all_hdrs = " ".join(f"{h.name}: {h.value}" for h in (req.request_headers + req.response_headers))
            if needle in all_hdrs.lower():
                matches.append({
                    "evidence_id": req.evidence_id,
                    "field": "headers",
                    "status": req.status,
                    "snippet": _extract_snippet(all_hdrs),
                })
        if "request_body" in search_fields and req.request_body_excerpt and needle in req.request_body_excerpt.lower():
            matches.append({
                "evidence_id": req.evidence_id,
                "field": "request_body",
                "status": req.status,
                "snippet": _extract_snippet(req.request_body_excerpt),
            })
        if "response_body" in search_fields and req.response_body_excerpt and needle in req.response_body_excerpt.lower():
            matches.append({
                "evidence_id": req.evidence_id,
                "field": "response_body",
                "status": req.status,
                "snippet": _extract_snippet(req.response_body_excerpt),
            })

    if "console" in search_fields:
        for con in store.console_entries:
            if needle in con.console_message.lower():
                matches.append({
                    "evidence_id": con.evidence_id,
                    "field": "console",
                    "level": con.console_level,
                    "url": con.console_url,
                    "snippet": _extract_snippet(con.console_message),
                })

    truncated = len(matches) > limit
    return {
        "matches": matches[:limit],
        "total_matches": len(matches),
        "truncated": truncated,
    }


def get_timeline(
    store: EvidenceStore,
    start: str | None = None,
    end: str | None = None,
    limit: int = 40,
) -> dict[str, Any]:
    try:
        limit = max(1, min(int(limit), 150))
    except (ValueError, TypeError):
        return {"error": "limit must be an integer"}

    events = []
    for ev in store.all_events_sorted():
        if start and ev.started_at and ev.started_at < start:
            continue
        if end and ev.started_at and ev.started_at > end:
            continue
        if ev.kind == "request":
            ev_item: dict[str, Any] = {
                "evidence_id": ev.evidence_id,
                "kind": "request",
                "started_at": ev.started_at,
                "method": ev.method,
                "path": ev.path,
                "status": ev.status,
                "time_ms": ev.time_ms,
            }
            if ev.failure_text:
                ev_item["_failureText"] = ev.failure_text
            events.append(ev_item)
        else:
            events.append({
                "evidence_id": ev.evidence_id,
                "kind": "console",
                "started_at": ev.started_at,
                "level": ev.console_level,
                "url": ev.console_url,
                "message": ev.console_message[:160],
            })

    truncated = len(events) > limit
    return {
        "events": events[:limit],
        "total_events": len(events),
        "truncated": truncated,
    }


def get_console_errors(store: EvidenceStore, limit: int = 20) -> dict[str, Any]:
    try:
        limit = max(1, min(int(limit), 100))
    except (ValueError, TypeError):
        return {"error": "limit must be an integer"}

    errors = []
    for con in store.console_entries:
        if con.console_level in ("error", "warn", "warning", "exception", "assert"):
            errors.append({
                "evidence_id": con.evidence_id,
                "started_at": con.started_at,
                "level": con.console_level,
                "url": con.console_url,
                "message": con.console_message[:300],
            })

    truncated = len(errors) > limit
    return {
        "errors": errors[:limit],
        "total_errors": len(errors),
        "truncated": truncated,
    }


def get_session_stats(store: EvidenceStore) -> dict[str, Any]:
    total = len(store.requests)
    histogram: dict[str, int] = {"2xx": 0, "3xx": 0, "4xx": 0, "5xx": 0, "status_0_or_neg1": 0, "other": 0}
    failed_count = 0
    slow_requests = []
    hosts: set[str] = set()
    paths: set[str] = set()
    pages: set[str] = set()
    timestamps: list[str] = []

    for r in store.requests:
        if r.host:
            hosts.add(r.host)
        if r.path:
            paths.add(r.path.split("?")[0])
        if r.page_ref:
            pages.add(r.page_ref)
        if r.started_at:
            timestamps.append(r.started_at)

        if r.status <= 0:
            histogram["status_0_or_neg1"] += 1
            failed_count += 1
        elif 200 <= r.status < 300:
            histogram["2xx"] += 1
        elif 300 <= r.status < 400:
            histogram["3xx"] += 1
        elif 400 <= r.status < 500:
            histogram["4xx"] += 1
            failed_count += 1
        elif 500 <= r.status < 600:
            histogram["5xx"] += 1
            failed_count += 1
        else:
            histogram["other"] += 1

        if r.time_ms >= 3000:
            slow_requests.append({
                "evidence_id": r.evidence_id,
                "path": r.path,
                "time_ms": r.time_ms,
                "status": r.status,
            })

    timestamps.sort()
    failure_rate = round(failed_count / total, 4) if total > 0 else 0.0

    return {
        "total_requests": total,
        "status_histogram": histogram,
        "failed_requests_count": failed_count,
        "failure_rate": failure_rate,
        "distinct_hosts": sorted(hosts)[:25],
        "distinct_paths": sorted(paths)[:35],
        "distinct_page_ref_count": len(pages),
        "console_error_count": len(store.console_entries),
        "slow_requests_over_3000ms": slow_requests[:10],
        "time_span": {
            "first_event": timestamps[0] if timestamps else None,
            "last_event": timestamps[-1] if timestamps else None,
        },
        "single_user_session": True,
        "truncated": False,
    }


TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_failed_requests",
            "description": "Find 4xx, 5xx, and status-0 (blocked/CORS/network failure) HTTP requests in the HAR session.",
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "min_status": {
                        "type": "integer",
                        "description": "Minimum HTTP status code to treat as failed (default 400).",
                    },
                    "include_status_zero": {
                        "type": "boolean",
                        "description": "Whether to include status 0 requests (CORS, aborted, network drop).",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum entries to return (default 20).",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_request",
            "description": "Inspect full redacted details (headers, status, timing, request/response body excerpts) for a specific evidence_id such as R0001 or C0000.",
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "required": ["evidence_id"],
                "properties": {
                    "evidence_id": {
                        "type": "string",
                        "description": "The Evidence ID to inspect (e.g. 'R0001').",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_entries",
            "description": "Case-insensitive substring search across URLs, headers, request bodies, response bodies, and console logs.",
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "required": ["pattern"],
                "properties": {
                    "pattern": {
                        "type": "string",
                        "description": "Plain-text substring to search for (no regex).",
                    },
                    "fields": {
                        "type": "array",
                        "items": {
                            "type": "string",
                            "enum": ["url", "headers", "request_body", "response_body", "console"],
                        },
                        "description": "Fields to search within.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Max matches to return (default 20).",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_timeline",
            "description": "Get chronologically ordered network requests and console events within an optional ISO timestamp window.",
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "start": {
                        "type": ["string", "null"],
                        "description": "Optional ISO start timestamp filter.",
                    },
                    "end": {
                        "type": ["string", "null"],
                        "description": "Optional ISO end timestamp filter.",
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Maximum events to return (default 40).",
                    },
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_console_errors",
            "description": "Retrieve JavaScript console errors and warnings captured during the browser session.",
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "limit": {
                        "type": "integer",
                        "description": "Maximum console errors to return (default 20).",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_session_stats",
            "description": "Get overall session statistics: total request count, HTTP status histogram, failure rate, slow requests (>3s), distinct hosts/paths, and page count.",
            "parameters": {
                "type": "object",
                "additionalProperties": False,
                "properties": {},
            },
        },
    },
]


def execute_tool_call(
    store: EvidenceStore,
    tool_name: str,
    raw_arguments: str | dict[str, Any],
) -> tuple[str, set[str]]:
    """Execute a tool call by name and return (compact_json_str, exposed_evidence_ids)."""
    if isinstance(raw_arguments, str):
        if not raw_arguments.strip():
            args: dict[str, Any] = {}
        else:
            try:
                args = json.loads(raw_arguments)
            except Exception as exc:
                return _cap_tool_output({"error": f"Invalid JSON arguments: {exc}"})
    elif isinstance(raw_arguments, dict):
        args = raw_arguments
    else:
        return _cap_tool_output({"error": "Tool arguments must be a JSON object"})

    if not isinstance(args, dict):
        return _cap_tool_output({"error": "Tool arguments must decode to a JSON object"})

    try:
        if tool_name == "list_failed_requests":
            res = list_failed_requests(
                store,
                min_status=args.get("min_status", 400),
                include_status_zero=args.get("include_status_zero", True),
                limit=args.get("limit", 20),
            )
        elif tool_name == "get_request":
            res = get_request(store, evidence_id=args.get("evidence_id", ""))
        elif tool_name == "search_entries":
            res = search_entries(
                store,
                pattern=args.get("pattern", ""),
                fields=args.get("fields"),
                limit=args.get("limit", 20),
            )
        elif tool_name == "get_timeline":
            res = get_timeline(
                store,
                start=args.get("start"),
                end=args.get("end"),
                limit=args.get("limit", 40),
            )
        elif tool_name == "get_console_errors":
            res = get_console_errors(store, limit=args.get("limit", 20))
        elif tool_name == "get_session_stats":
            res = get_session_stats(store)
        else:
            res = {"error": f"Unknown tool '{tool_name}'"}
    except Exception as exc:
        res = {"error": f"Tool execution error in {tool_name}: {exc}"}

    return _cap_tool_output(res)
