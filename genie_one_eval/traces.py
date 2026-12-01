"""Reads Genie One answers from the Unity Gateway trace table (config `traces.table`).

One row per Genie response: who asked, the question and answer, what Genie cited, Genie's own
time split into search & plan / querying / writing, and how many SQL queries and agent calls it made.
Covers every Genie channel, including view_ask (`managed_mcp_server_app`) and genie_ask
(`managed_mcp_server`).
"""
from __future__ import annotations

import json
import re
import time

from . import config as C

ROOT_SPAN = "invoke_agent GenieOne"
_TABLE = re.compile(r"^[A-Za-z0-9_`\-]+(\.[A-Za-z0-9_`\-]+){2}$")

SQL = """
WITH spans AS (
  SELECT * FROM {table}
  WHERE date >= current_date() - INTERVAL {days} DAYS
    AND attributes:workspace_id::string = :workspace_id
),
roots AS (
  SELECT trace_id, time AS asked_at, start_time_unix_nano AS t0, end_time_unix_nano AS t1,
         attributes:['databricks.genie.response_id']::string     AS response_id,
         attributes:['gen_ai.conversation.id']::string            AS conversation_id,
         attributes:['databricks.genie.channel']::string          AS channel,
         attributes:['databricks.genie.surface']::string          AS surface,
         attributes:['databricks.genie.status']::string           AS status,
         attributes:['enduser.id']::string                        AS user_id,
         attributes:['databricks.genie.requester_id']::string     AS requester_id,
         attributes:['gen_ai.input.messages']::string             AS input_messages,
         attributes:['gen_ai.output.messages']::string            AS output_messages,
         attributes:['databricks.genie.citations']::string        AS citations,
         attributes:['databricks.trace.payload_truncated']::string AS payload_truncated
  FROM spans
  WHERE name = '{root}' AND {where}
),
tools AS (
  SELECT trace_id,
         count_if(name = 'execute_tool execute_sql_query') AS sql_count,
         count_if(name LIKE 'execute_tool ask_genie_space%') AS agent_calls,
         collect_list(CASE WHEN name LIKE 'execute_tool ask_genie_space%'
                           THEN attributes:['gen_ai.tool.call.arguments']::string END) AS agent_args,
         min(start_time_unix_nano) AS first_tool, max(end_time_unix_nano) AS last_tool
  FROM spans WHERE name LIKE 'execute_tool %' GROUP BY trace_id
)
SELECT r.*, coalesce(t.sql_count, 0) AS sql_count, coalesce(t.agent_calls, 0) AS agent_calls,
       t.agent_args, t.first_tool, t.last_tool
FROM roots r LEFT JOIN tools t USING (trace_id)
ORDER BY r.asked_at
"""


def _first_text(messages: str | None, role: str | None = None, last: bool = False) -> str:
    """Text out of gen_ai.input/output.messages: [{role, parts: [{type, content}]}]."""
    try:
        msgs = json.loads(messages or "[]")
    except ValueError:
        return ""
    texts = [p.get("content", "") for m in msgs if not role or m.get("role") == role
             for p in (m.get("parts") or []) if p.get("type") == "text" and p.get("content")]
    return (texts[-1] if last else texts[0]) if texts else ""


def _final_answer(messages: str | None) -> str:
    """Genie's final reply: every text part of the last assistant message that has text
    (a long answer comes as several parts: headline, chart placeholders, detail). Charts are dropped."""
    try:
        msgs = json.loads(messages or "[]")
    except ValueError:
        return ""
    for m in reversed(msgs):
        if m.get("role") != "assistant":
            continue
        texts = [p.get("content", "") for p in (m.get("parts") or []) if p.get("type") == "text" and p.get("content")]
        texts = [t for t in texts if not t.strip().startswith("![Visualization]")]
        if texts:
            return "\n\n".join(texts)
    return ""


def _citations(raw: str | None) -> list[dict]:
    try:
        return [{"type": c.get("asset_type"), "id": c.get("identifier")} for c in json.loads(raw or "[]")]
    except (ValueError, AttributeError):
        return []


def _agent_ids(args: list | None) -> list[str]:
    ids = []
    for a in args or []:
        try:
            d = json.loads(a) if isinstance(a, str) else (a or {})
        except ValueError:
            continue
        ids += [str(v) for k, v in d.items() if "space" in k.lower() and v]
    return sorted(set(ids))


TIMELINE_SQL = """
WITH spans AS (
  SELECT * FROM {table}
  WHERE date >= current_date() - INTERVAL {days} DAYS
    AND attributes:workspace_id::string = :workspace_id
),
roots AS (
  SELECT trace_id, attributes:['databricks.genie.response_id']::string AS response_id
  FROM spans WHERE name = '{root}' AND {where}
)
SELECT r.response_id, s.name, s.start_time_unix_nano AS start_ns, s.end_time_unix_nano AS end_ns,
       s.attributes:['gen_ai.tool.call.arguments']::string AS args
FROM spans s JOIN roots r USING (trace_id)
WHERE s.name = '{root}' OR s.name LIKE 'execute_tool %'
ORDER BY r.response_id, s.start_time_unix_nano
"""


def _prepare(cfg: dict, response_ids: list[str] | None, days: int | None):
    from databricks.sdk.service.sql import StatementParameterListItem as P

    table = C.get(cfg, "traces.table")
    if not _TABLE.match(table):
        raise C.ConfigError(f"traces.table must be catalog.schema.table, not {table!r}")
    days = int(days or C.get(cfg, "traces.lookback_days", required=False, default=14))
    params = [P(name="workspace_id", value=str(C.get(cfg, "workspace.workspace_id")))]
    where = "TRUE"
    if response_ids:
        names = [f"r{i}" for i in range(len(response_ids))]
        params += [P(name=n, value=v) for n, v in zip(names, response_ids)]
        where = f"attributes:['databricks.genie.response_id']::string IN ({', '.join(':' + n for n in names)})"
    return table, days, params, where


def timeline(cfg: dict, response_ids: list[str], days: int | None = None) -> dict[str, list[dict]]:
    """Each answer's Genie spans with real start / end times (ns): the root span, every SQL query
    and Genie agent call (with its query or arguments). For drawing the answer's trace in MLflow."""
    table, days, params, where = _prepare(cfg, response_ids, days)
    rows = _run(cfg, TIMELINE_SQL.format(table=table, days=days, root=ROOT_SPAN, where=where), params)
    out: dict[str, list[dict]] = {}
    for x in rows:
        args = {}
        try:
            args = json.loads(x.get("args") or "{}") or {}
        except ValueError:
            pass
        out.setdefault(x["response_id"], []).append({
            "name": x["name"], "start_ns": int(x["start_ns"]), "end_ns": int(x["end_ns"]),
            "query": args.get("query") if isinstance(args, dict) else None,
        })
    return out


def fetch(cfg: dict, response_ids: list[str] | None = None, days: int | None = None) -> list[dict]:
    """Genie answers from the trace table, by response ID (or every answer in the window if None)."""
    table, days, params, where = _prepare(cfg, response_ids, days)
    rows = _run(cfg, SQL.format(table=table, days=days, root=ROOT_SPAN, where=where), params)
    return [_shape(x) for x in rows]


def _run(cfg: dict, sql: str, params: list) -> list[dict]:
    from databricks.sdk import WorkspaceClient

    w = WorkspaceClient(profile=C.get(cfg, "auth.databricks_profile"))
    r = w.statement_execution.execute_statement(statement=sql, warehouse_id=C.get(cfg, "workspace.sql_warehouse_id"),
                                                parameters=params, wait_timeout="50s")
    while r.status.state.value in ("PENDING", "RUNNING"):
        time.sleep(1)
        r = w.statement_execution.get_statement(r.statement_id)
    if r.status.state.value != "SUCCEEDED":
        raise RuntimeError(f"Trace query {r.status.state.value}: {r.status.error.message if r.status.error else ''}")
    cols = [c.name for c in r.manifest.schema.columns]
    rows = [dict(zip(cols, v)) for v in ((r.result.data_array if r.result else None) or [])]
    # More result chunks for large windows
    chunk = r.result
    while chunk and chunk.next_chunk_index:
        chunk = w.statement_execution.get_statement_result_chunk_n(r.statement_id, chunk.next_chunk_index)
        rows += [dict(zip(cols, v)) for v in (chunk.data_array or [])]
    return rows


def _shape(x: dict) -> dict:
    n = lambda k: int(x[k]) if x.get(k) not in (None, "") else None
    t0, t1, f, l = n("t0"), n("t1"), n("first_tool"), n("last_tool")
    ms = lambda a, b: round((b - a) / 1e6) if (a is not None and b is not None) else None
    agent_args = x.get("agent_args")
    if isinstance(agent_args, str):
        try:
            agent_args = json.loads(agent_args)
        except ValueError:
            agent_args = []
    return {
        "response_id": x.get("response_id"),
        "conversation_id": x.get("conversation_id"),
        "asked_at": x.get("asked_at"),
        "channel": x.get("channel"),
        "surface": x.get("surface"),
        "trace_status": x.get("status"),
        "user_id": x.get("user_id"),
        "requester_id": x.get("requester_id"),
        "question": _first_text(x.get("input_messages"), role="user"),
        "answer": _final_answer(x.get("output_messages")),
        "citations": _citations(x.get("citations")),
        "genie_total_ms": ms(t0, t1),
        "search_plan_ms": ms(t0, f if f is not None else t1),
        "querying_ms": ms(f, l),
        "writing_ms": ms(l if l is not None else t1, t1),
        "trace_sql_count": int(x.get("sql_count") or 0),
        "trace_agent_calls": int(x.get("agent_calls") or 0),
        "agent_ids": _agent_ids(agent_args),
        "payload_truncated": str(x.get("payload_truncated")).lower() == "true",
    }
