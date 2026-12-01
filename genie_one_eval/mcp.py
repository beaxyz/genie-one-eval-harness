"""Minimal client for the Genie One MCP server, and safe summaries of Genie's step list.

Two ways to connect (config `auth.mcp_connection`):
  direct - JSON-RPC over HTTPS (MCP streamable HTTP) to `genie.mcp_url`, signed in with the
           Databricks CLI profile `auth.databricks_profile` (databricks-sdk handles OAuth)
  ug     - through `ug mcp-proxy` (stdio), if the Unity Gateway CLI is installed

The client declares MCP Apps support, so the server offers view_ask / view_poll_response,
the same tools the ChatGPT/Codex app's panel uses.

IMPORTANT: raw tool output can embed short-lived access tokens (Genie's panel data does).
Never write raw results to disk or upload them: use summarise_steps(), which keeps only
step names, timings and counts.
"""
from __future__ import annotations

import json
import queue
import subprocess
import threading
import time

from . import config as C

PROTOCOL = "2025-06-18"
UI_CAPS = {"extensions": {"io.modelcontextprotocol/ui": {"mimeTypes": ["text/html;profile=mcp-app"]}}}


class McpError(Exception):
    pass


class _Direct:
    def __init__(self, url: str, profile: str):
        import requests
        from databricks.sdk.core import Config

        self.url, self.http = url, requests.Session()
        self.cfg = Config(profile=profile)
        self.session_id: str | None = None

    def _headers(self) -> dict:
        h = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
             "MCP-Protocol-Version": PROTOCOL}
        h.update(self.cfg.authenticate())
        if self.session_id:
            h["Mcp-Session-Id"] = self.session_id
        return h

    def send(self, msg: dict, timeout: float) -> dict | None:
        r = self.http.post(self.url, headers=self._headers(), data=json.dumps(msg), timeout=timeout)
        if r.status_code >= 400:
            raise McpError(f"HTTP {r.status_code} from MCP server: {r.text[:300]}")
        self.session_id = r.headers.get("Mcp-Session-Id") or self.session_id
        if "id" not in msg or not r.content:
            return None
        if r.headers.get("Content-Type", "").startswith("text/event-stream"):
            for line in r.text.splitlines():           # one JSON-RPC message per `data:` line
                if line.startswith("data:"):
                    m = json.loads(line[5:].strip())
                    if m.get("id") == msg["id"]:
                        return m
            raise McpError("no response in event stream")
        return r.json()

    def close(self):
        self.http.close()


class _Ug:
    def __init__(self, ug: str, url: str, host: str, profile: str):
        self.p = subprocess.Popen([ug, "mcp-proxy", "--url", url, "--host", host, "--profile", profile],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                  text=True, bufsize=1)
        self.q: queue.Queue = queue.Queue()
        threading.Thread(target=lambda: [self.q.put(json.loads(l)) for l in self.p.stdout], daemon=True).start()

    def send(self, msg: dict, timeout: float) -> dict | None:
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()
        if "id" not in msg:
            return None
        end = time.time() + timeout
        while time.time() < end:
            try:
                m = self.q.get(timeout=max(0.1, end - time.time()))
            except queue.Empty:
                break
            if m.get("id") == msg["id"]:
                return m
        raise McpError("timed out waiting for the MCP server")

    def close(self):
        self.p.terminate()


class GenieMcp:
    """with GenieMcp(cfg) as g: g.call_tool('view_poll_response', {...})"""

    def __init__(self, cfg: dict):
        url = C.get(cfg, "genie.mcp_url")
        profile = C.get(cfg, "auth.databricks_profile")
        mode = C.get(cfg, "auth.mcp_connection", required=False, default="direct")
        if mode == "ug":
            self.t = _Ug(C.get(cfg, "auth.ug_path", required=False, default="ug"), url, C.get(cfg, "workspace.host"), profile)
        elif mode == "direct":
            self.t = _Direct(url, profile)
        else:
            raise C.ConfigError(f"auth.mcp_connection must be 'direct' or 'ug', not {mode!r}")
        self.n = 0
        init = self._rpc("initialize", {"protocolVersion": PROTOCOL, "capabilities": UI_CAPS,
                                        "clientInfo": {"name": "genie-one-eval", "version": "0.2"}})
        if "error" in (init or {}):
            raise McpError(f"initialize failed: {init['error']}")
        self.t.send({"jsonrpc": "2.0", "method": "notifications/initialized"}, 30)

    def _rpc(self, method: str, params: dict, timeout: float = 120) -> dict:
        self.n += 1
        return self.t.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params}, timeout) or {}

    def call_tool(self, name: str, args: dict, timeout: float = 120) -> dict:
        r = self._rpc("tools/call", {"name": name, "arguments": args}, timeout)
        if "error" in r:
            raise McpError(f"{name}: {r['error'].get('message', r['error'])}")
        res = r.get("result") or {}
        if res.get("isError"):
            raise McpError(f"{name}: tool returned an error")
        return res

    def close(self):
        self.t.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _items(result: dict) -> tuple[str | None, list[dict]]:
    body = result.get("structuredContent")
    if not isinstance(body, dict):
        body = {}
        for c in result.get("content", []) or []:
            try:
                body = json.loads(c.get("text", ""))
                break
            except (ValueError, TypeError):
                pass
    raw = body.get("items_json") or body.get("items") or []
    items = [json.loads(x) if isinstance(x, str) else x for x in raw]
    return body.get("status"), [i for i in items if isinstance(i, dict)]


def summarise_steps(result: dict, genie_called_at_ms: int | None = None) -> dict:
    """Safe summary of a view_poll_response result: names, timings, counts. No step text, SQL or answer."""
    status, items = _items(result)
    names, times = [], []
    final_ms = None
    for it in items:
        at = it.get("created_at")
        at_ms = int(at * 1000) if isinstance(at, (int, float)) else None
        if it.get("type") == "function_call":
            name = it.get("name") or "function_call"
        elif it.get("type") == "message":
            name = (it.get("metadata") or {}).get("ui_type") or "message"
            if name != "THOUGHT" and at_ms:
                final_ms = at_ms
        else:
            continue
        names.append(name)
        times.append(at_ms)
    first = next((t for t in times if t), None)
    rel = lambda t: (t - genie_called_at_ms) if (t and genie_called_at_ms) else None
    return {
        "steps_status": status,
        "used_memory": "episode_fetch" in names,
        "sql_count": names.count("execute_sql_query"),
        "agent_calls": sum(1 for n in names if n.startswith(("ask_genie_space", "query_space"))),
        "first_step_after_call_ms": rel(first),
        "final_answer_after_call_ms": rel(final_ms),
        "step_names": names,
        "step_offsets_ms": [(t - first) if (t and first) else None for t in times],
    }


def final_answer(result: dict) -> str:
    """Genie's final answer text from a view_poll_response result (for organiser-side scoring only;
    never part of what the collector uploads). Any token-like strings are blanked."""
    import re
    _, items = _items(result)
    text = ""
    for it in items:
        if it.get("type") == "message" and ((it.get("metadata") or {}).get("ui_type") or "message") != "THOUGHT":
            text = "".join(c.get("text", "") for c in it.get("content", []) or [] if isinstance(c, dict))
    return re.sub(r"eyJ[A-Za-z0-9_\-]{20,}\.[A-Za-z0-9_\-.]+", "<redacted>", text)


def fetch_steps(g: GenieMcp, conversation_id: str, response_id: str, genie_called_at_ms: int | None) -> dict:
    """Genie's step list for a finished (or running) response, as the app panel would see it."""
    res = g.call_tool("view_poll_response", {"conversation_id": conversation_id, "response_id": response_id}, timeout=60)
    return summarise_steps(res, genie_called_at_ms)
