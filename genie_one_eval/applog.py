"""Reads the ChatGPT/Codex app's local session logs (~/.codex/sessions/**/rollout-*.jsonl).

One row per Genie One call (view_ask or genie_ask): when the person sent the message, when the
app called Genie, when the app's turn ended, and Genie's response / conversation IDs.
Only timings and IDs are returned: never the question, the answer or any other chat content.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

ASK_TOOLS = ("view_ask", "genie_ask")


def _json_in(result) -> dict:
    """MCP results arrive as text content holding JSON (or structuredContent); return the dict."""
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            return {}
    if not isinstance(result, dict):
        return {}
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"]
    for c in result.get("content", []) or []:
        try:
            body = json.loads(c.get("text", ""))
            if isinstance(body, dict):
                return body
        except (ValueError, TypeError, AttributeError):
            pass
    return {}


def _ms(v) -> int | None:
    """ISO timestamp, epoch seconds or epoch ms -> epoch ms."""
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return int(v if v > 1e12 else v * 1000)
    return int(datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp() * 1000)


def rollout_files(sessions_dir: str, since: datetime) -> list[Path]:
    root = Path(sessions_dir)
    cutoff = since.timestamp()
    return sorted(p for p in root.glob("**/rollout-*.jsonl") if p.stat().st_mtime >= cutoff)


def genie_calls(path: Path, originators: list[str] | None = None) -> list[dict]:
    """Genie calls in one session log. Skips sessions whose originator isn't in `originators`."""
    meta: dict = {}
    sent: dict[str, int] = {}       # turn_id -> when the person's message was sent (first in the turn)
    turn_end: dict[str, int] = {}   # turn_id -> when the app's turn ended
    calls: list[dict] = []
    with path.open() as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            p = e.get("payload") or {}
            if e.get("type") == "session_meta":
                meta = p
                if originators and p.get("originator") not in originators:
                    return []
                continue
            if e.get("type") != "event_msg":
                continue
            t = p.get("type")
            turn = p.get("turn_id")
            if t == "item_completed":
                item = p.get("item") or {}
                kind = item.get("type")
                if kind == "UserMessage" and turn and turn not in sent:
                    sent[turn] = p.get("started_at_ms") or _ms(e.get("timestamp"))
                elif kind == "McpToolCall" and item.get("tool") in ASK_TOOLS:
                    body = _json_in(item.get("result"))
                    calls.append({
                        "turn_id": turn,
                        "server": item.get("server"),
                        "tool": item.get("tool"),
                        "call_status": item.get("status"),
                        "genie_called_at_ms": p.get("started_at_ms"),
                        "genie_call_returned_at_ms": p.get("completed_at_ms"),
                        "response_id": body.get("response_id"),
                        "conversation_id": body.get("conversation_id"),
                        "genie_link": body.get("deep_link"),
                    })
            elif t == "task_complete" and turn:
                turn_end[turn] = _ms(e.get("timestamp")) or _ms(p.get("completed_at"))  # event time has ms precision
    rows = []
    for c in calls:
        s, end = sent.get(c["turn_id"]), turn_end.get(c["turn_id"])
        c.update({
            "session_file": path.name,
            "originator": meta.get("originator"),
            "sent_at_ms": s,
            "turn_ended_at_ms": end,
            "app_before_genie_ms": (c["genie_called_at_ms"] - s) if (s and c["genie_called_at_ms"]) else None,
        })
        rows.append(c)
    return rows


def iso(ms: int | None) -> str | None:
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat() if ms else None
