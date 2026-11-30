# /// script
# requires-python = ">=3.10"
# dependencies = ["mlflow[databricks]>=3.4", "databricks-sdk>=0.50"]
# ///
"""Genie vs Codex eval: run questions through Codex, collect timings/tokens, score in MLflow.

  uv run geval.py run    --scenario A --tag dry1          # ask every question via Codex CLI
  uv run geval.py enrich --tag dry1                       # add Databricks-side timings (Genie traces / query history)
  uv run geval.py log    --tag dry1                       # score + log one MLflow run per scenario

Scenarios -> Codex home (each is an isolated CODEX_HOME, see codex_homes/*/config.toml):
  A = genie (as is) · B = arm_plugin (skill + DBSQL MCP) · C = genie (after curation)
"""
import argparse, glob, json, os, re, statistics, subprocess, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROFILE = "app-demo"                       # Databricks CLI profile (fevm-app-demo)
WAREHOUSE = "3a90cd1c7574e62f"
WORKSPACE_ID = "7474647395798045"
EXPERIMENT = "/Shared/arm-genie-codex-eval"
TRACE_TABLE = "uaigw_fe.uaigw_schema.unity_gateway_otel_spans"
HOMES = {"A": "genie", "B": "arm_plugin", "C": "genie", "C_noagent": "genie", "C_agent": "genie",
         "genie_one_tuned": "genie_one_tuned", "agent_direct": "agent_direct"}
LABELS = {"A": "A Codex->Genie One (as is)", "B": "B Codex+plugin (DBSQL)", "C": "C Codex->Genie One (curated)",
          "C_noagent": "C Genie One curated, instructed: no agent", "C_agent": "C Genie One curated, instructed: People agent",
          "genie_one_tuned": "Genie One curated + tuned (concise rule + Codex wrapper)",
          "agent_direct": "Codex -> People agent directly (+ Codex wrapper)"}
WS_INSTRUCTIONS = "/Workspace/.genie_workspace_instructions.md"


def load_questions():
    return json.loads((ROOT / "questions.json").read_text())


def out_dir(tag, scenario):
    d = ROOT / "results" / tag / scenario
    d.mkdir(parents=True, exist_ok=True)
    return d


# ---------------------------------------------------------------- 1. run
def ask_codex(scenario, question, d, stem):
    """Submit one question with `codex exec`; return (thread_id, wall_ms, codex_home).
    Same as typing in a terminal:  CODEX_HOME=codex_homes/<x> codex exec --json ... "<question>"
    """
    home = ROOT / "codex_homes" / HOMES[scenario]
    work = d / "work"; work.mkdir(exist_ok=True)          # empty, read-only working dir
    cmd = ["codex", "exec", "--json", "--skip-git-repo-check", "--strict-config",
           "-C", str(work), "-o", str(d / f"{stem}.answer.md"), question]
    env = {**os.environ, "CODEX_HOME": str(home)}
    t0 = time.time()
    p = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=900, stdin=subprocess.DEVNULL)
    wall_ms = int((time.time() - t0) * 1000)
    (d / f"{stem}.events.jsonl").write_text(p.stdout)
    if p.returncode:
        (d / f"{stem}.stderr.txt").write_text(p.stderr)
    tid = next((json.loads(l)["thread_id"] for l in p.stdout.splitlines()
                if l.startswith('{"type":"thread.started"')), None)
    return tid, wall_ms, home


def find_rollout(home, thread_id):
    hits = glob.glob(str(home / "sessions" / "**" / f"rollout-*{thread_id}.jsonl"), recursive=True)
    return Path(hits[0]) if hits else None


def _json_in(result):
    """MCP results arrive as text content holding JSON; pull out the dict if there is one."""
    for c in (result or {}).get("content", []):
        try:
            return json.loads(c.get("text", ""))
        except (ValueError, TypeError):
            pass
    return (result or {}).get("structured_content") or {}


def parse_rollout(path):
    """Codex session log -> timings, MCP calls, tokens, Genie/SQL ids."""
    rec = {"mcp_calls": [], "genie_conversation_ids": [], "genie_response_ids": [], "sql_statement_ids": []}
    first_input = None
    for line in path.open():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        p = e.get("payload") or {}
        t = p.get("type")
        if e.get("type") == "session_meta":
            rec["session_id"] = p.get("id")
        elif t == "task_complete":
            rec["codex_total_ms"] = p.get("duration_ms")
            rec["time_to_first_token_ms"] = p.get("time_to_first_token_ms")
            rec["answer"] = p.get("last_agent_message")
        elif t == "token_count" and p.get("info"):
            u = p["info"]["total_token_usage"]
            rec["tokens"] = u
            if first_input is None:      # size of the first model request = session-start context
                first_input = p["info"]["last_token_usage"]["input_tokens"]
        elif t == "item_completed" and (p.get("item") or {}).get("type") == "McpToolCall":
            it = p["item"]; dur = it.get("duration") or {}
            ms = int(dur.get("secs", 0) * 1000 + dur.get("nanos", 0) / 1e6)
            body = _json_in(it.get("result"))
            rec["mcp_calls"].append({"server": it.get("server"), "tool": it.get("tool"), "status": it.get("status"),
                                     "ms": ms, "start_ms": p.get("started_at_ms"), "end_ms": p.get("completed_at_ms"),
                                     "arguments": it.get("arguments")})
            if isinstance(body, dict):
                if body.get("conversation_id"):
                    rec["genie_conversation_ids"].append(body["conversation_id"])
                if body.get("response_id"):
                    rec["genie_response_ids"].append(body["response_id"])
                if body.get("statement_id"):
                    rec["sql_statement_ids"].append(body["statement_id"])
    rec["session_start_input_tokens"] = first_input
    rec["genie_conversation_ids"] = sorted(set(rec["genie_conversation_ids"]))
    rec["genie_response_ids"] = sorted(set(rec["genie_response_ids"]))
    rec["sql_statement_ids"] = sorted(set(rec["sql_statement_ids"]))
    calls = rec["mcp_calls"]
    rec["mcp_ms"] = sum(c["ms"] for c in calls)
    # Genie: from first genie_ask start to last poll end (Codex re-polls, so this is the Genie wait window)
    # Genie One tools, or a Genie agent's own MCP tools (query_space_<id> / poll_response_<id>)
    is_genie = lambda t: t in ("genie_ask", "genie_poll_response", "genie_get_query_result") or t.startswith(("query_space_", "poll_response_"))
    g = [c for c in calls if is_genie(c["tool"] or "") and c["start_ms"]]
    rec["genie_window_ms"] = (max(c["end_ms"] for c in g) - min(c["start_ms"] for c in g)) if g else None
    # Codex model turns spent between polls ("poll again?") = MCP polling overhead, not Genie thinking
    rec["n_genie_polls"] = sum(1 for c in g if c["tool"] == "genie_poll_response" or c["tool"].startswith("poll_response_"))
    rec["genie_poll_gap_ms"] = sum(max(0, b["start_ms"] - a["end_ms"]) for a, b in zip(g, g[1:])) if g else None
    busy = rec["genie_window_ms"] if rec["genie_window_ms"] is not None else rec["mcp_ms"]
    rec["codex_ms"] = (rec.get("codex_total_ms") or 0) - busy
    rec["n_mcp_calls"] = len(calls)
    return rec


def set_ws_instructions(path):
    """Upload a Genie One workspace-instructions file (overwrites), then wait for it to reach chat (~30s per docs)."""
    subprocess.run(["databricks", "-p", PROFILE, "workspace", "import", WS_INSTRUCTIONS, "--file", str(path),
                    "--format", "AUTO", "--overwrite"], check=True)
    print(f"workspace instructions <- {path}; waiting 45s"); time.sleep(45)


def cmd_run(a):
    qs = [q for q in load_questions() if not a.only or q["id"] in a.only.split(",")]
    if a.ws_instructions:
        set_ws_instructions(a.ws_instructions)
    d = out_dir(a.tag, a.scenario)
    log = d / "runs.jsonl"
    for rep in range(1, a.repeats + 1):
        for q in qs:
            stem = f"{q['id']}_r{rep}"
            print(f"[{a.scenario}] {stem}: {q['question'][:70]}", flush=True)
            tid, wall_ms, home = ask_codex(a.scenario, q["question"], d, stem)
            rp = find_rollout(home, tid) if tid else None
            rec = parse_rollout(rp) if rp else {"error": "no session log found"}
            rec.update({"scenario": a.scenario, "qid": q["id"], "rep": rep, "type": q["type"],
                        "ws_instructions": Path(a.ws_instructions).name if a.ws_instructions else None,
                        "question": q["question"], "thread_id": tid, "wall_ms": wall_ms,
                        "rollout": str(rp) if rp else None})
            with log.open("a") as f:
                f.write(json.dumps(rec) + "\n")
            print(f"    {wall_ms/1000:.1f}s total, codex {rec.get('codex_ms', 0)/1000:.1f}s, "
                  f"{rec.get('n_mcp_calls', 0)} MCP calls, {(rec.get('tokens') or {}).get('input_tokens')} input tokens")
    print(f"-> {log}")


# ---------------------------------------------------------------- 2. enrich
def sql(q):
    from databricks.sdk import WorkspaceClient
    w = WorkspaceClient(profile=PROFILE)
    r = w.statement_execution.execute_statement(statement=q, warehouse_id=WAREHOUSE, wait_timeout="50s")
    if r.status.state.value != "SUCCEEDED":
        raise RuntimeError(f"{r.status.state}: {r.status.error}")
    cols = [c.name for c in r.manifest.schema.columns]
    return [dict(zip(cols, row)) for row in (r.result.data_array or [])]


def genie_spans(response_ids):
    """Genie One OTel spans per Genie response (= one genie_ask): agent time + time per tool.
    Root span = 'invoke_agent GenieOne'; Genie's SQL steps = 'execute_tool execute_sql_query'."""
    ids = ",".join(f"'{c}'" for c in response_ids)
    rows = sql(f"""
      WITH roots AS (
        SELECT trace_id, variant_get(attributes, '$["databricks.genie.response_id"]', 'string') rid
        FROM {TRACE_TABLE}
        WHERE date >= current_date() - INTERVAL 7 DAYS
          AND name = 'invoke_agent GenieOne'
          AND variant_get(attributes, '$.workspace_id', 'string') = '{WORKSPACE_ID}'
          AND variant_get(attributes, '$["databricks.genie.response_id"]', 'string') IN ({ids}))
      SELECT r.rid, s.name, count(*) n,
             sum((s.end_time_unix_nano - s.start_time_unix_nano) / 1e6) ms
      FROM {TRACE_TABLE} s JOIN roots r USING (trace_id)
      WHERE s.date >= current_date() - INTERVAL 7 DAYS
      GROUP BY 1, 2""")
    out = {}
    for r in rows:
        o = out.setdefault(r["rid"], {"genie_agent_ms": 0, "genie_tools": {}})
        if r["name"] == "invoke_agent GenieOne":
            o["genie_agent_ms"] = float(r["ms"])
        elif r["name"].startswith("execute_tool"):
            o["genie_tools"][r["name"].removeprefix("execute_tool ")] = float(r["ms"])
    return out


def query_history(stmt_ids):
    ids = ",".join(f"'{s}'" for s in stmt_ids)
    rows = sql(f"""SELECT statement_id, total_duration_ms, execution_duration_ms, compilation_duration_ms,
                          waiting_at_capacity_duration_ms, read_rows
                   FROM system.query.history WHERE statement_id IN ({ids})""")
    return {r["statement_id"]: r for r in rows}


def _scen_dirs(a):
    want = set(a.scenarios.split(",")) if getattr(a, "scenarios", None) else None
    return [d for d in sorted((ROOT / "results" / a.tag).glob("*")) if not want or d.name in want]


def cmd_enrich(a):
    for scen_dir in _scen_dirs(a):
        f = scen_dir / "runs.jsonl"
        if not f.exists():
            continue
        recs = [json.loads(l) for l in f.open()]
        convs = sorted({c for r in recs for c in r.get("genie_response_ids", [])})
        stmts = sorted({s for r in recs for s in r.get("sql_statement_ids", [])})
        spans = genie_spans(convs) if convs else {}
        qh = query_history(stmts) if stmts else {}
        for r in recs:
            g = [spans[c] for c in r.get("genie_response_ids", []) if c in spans]
            if g:
                r["genie_agent_ms"] = sum(x["genie_agent_ms"] for x in g)
                r["genie_sql_ms"] = sum(v for x in g for k, v in x["genie_tools"].items() if "sql" in k.lower())
            elif r.get("genie_response_ids"):
                r["genie_agent_ms"] = None      # no trace yet (tracing off, or ingestion lag)
            s = [qh[i] for i in r.get("sql_statement_ids", []) if i in qh]
            if s:
                r["sql_total_ms"] = sum(float(x["total_duration_ms"] or 0) for x in s)
                r["sql_exec_ms"] = sum(float(x["execution_duration_ms"] or 0) for x in s)
        f.write_text("".join(json.dumps(r) + "\n" for r in recs))
        print(f"{scen_dir.name}: {len(convs)} Genie responses ({len(spans)} traced), "
              f"{len(stmts)} SQL statements ({len(qh)} in query history)")


# ---------------------------------------------------------------- 3. log + score
NUM = re.compile(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(%)?")


def numbers_in(text):
    out = []
    for m in NUM.finditer(text or ""):
        v = float(m.group(1).replace(",", "") + (m.group(2) or ""))
        out.append(v)
    return out


def make_scorers(qmap):
    from mlflow.genai.scorers import Correctness, scorer
    from mlflow.genai.judges import is_correct
    from mlflow.entities import Feedback

    @scorer
    def number_match(inputs, outputs, expectations):
        chk = expectations.get("check")
        if not chk or chk["kind"] not in ("number", "percent"):
            return None
        nums = numbers_in(outputs.get("response"))
        if chk["kind"] == "percent":
            nums += [n * 100 for n in nums if n < 1]
        hit = any(abs(n - chk["value"]) <= chk["tolerance"] for n in nums)
        return Feedback(value=hit, rationale=f"expected {chk['value']} ±{chk['tolerance']}; found {nums[:12]}")

    @scorer
    def facts_covered(inputs, outputs, expectations):
        """Multi-step only: judge each expected fact separately, pass if >= 4 of 5 (pass_rule)."""
        if expectations.get("type") != "multi_step":
            return None
        facts = expectations["expected_facts"]
        got = [is_correct(request=inputs["question"], response=outputs["response"], expected_facts=[f]) for f in facts]
        n = sum(1 for g in got if str(g.value).lower() == "yes")
        m = re.search(r"at least (\d+)", expectations.get("pass_rule", "") or "")
        need = int(m.group(1)) if m else max(1, round(0.8 * len(facts)))
        return Feedback(value=n >= need, rationale=f"{n}/{len(facts)} facts present (need {need}): "
                        + "; ".join(f"{'Y' if str(g.value).lower()=='yes' else 'N'} {f[:50]}" for g, f in zip(got, facts)))

    return [Correctness(), number_match, facts_covered]


def pct(xs, p):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = max(0, min(len(xs) - 1, round(p / 100 * len(xs) + 0.5) - 1))   # nearest-rank
    return xs[k]


def cmd_log(a):
    import mlflow
    os.environ.setdefault("DATABRICKS_CONFIG_PROFILE", PROFILE)
    mlflow.set_tracking_uri("databricks")
    mlflow.set_experiment(EXPERIMENT)
    qmap = {q["id"]: q for q in load_questions()}
    scorers = make_scorers(qmap)
    for scen_dir in _scen_dirs(a):
        f = scen_dir / "runs.jsonl"
        if not f.exists():
            continue
        s = scen_dir.name
        recs = [json.loads(l) for l in f.open()]
        def _exp(r):
            q = qmap[r["qid"]]
            # Correctness accepts expected_facts OR expected_response, not both -> facts only
            e = {"expected_facts": q["expected_facts"],
                 "check": q.get("check"), "type": r["type"], "pass_rule": q.get("pass_rule")}
            return {k: v for k, v in e.items() if v is not None}   # MLflow rejects None-valued expectations
        data = [{"inputs": {"question": r["question"]},
                 "outputs": {"response": r.get("answer") or ""},
                 "expectations": _exp(r)} for r in recs]
        with mlflow.start_run(run_name=f"{a.tag} · {LABELS.get(s, s)}"):
            mlflow.log_params({"scenario": s, "tag": a.tag, "codex_home": HOMES.get(s), "n_runs": len(recs)})
            mlflow.set_tags({"eval_tag": a.tag, "scenario": s})   # filter in the UI: tags.eval_tag = 'dry1'
            res = mlflow.genai.evaluate(data=data, scorers=scorers)
            tbl = res.result_df
            # per-run scores back onto the records, so one table has accuracy + latency + tokens
            for r, (_, row) in zip(recs, tbl.iterrows()):
                for col in ("correctness/value", "number_match/value", "facts_covered/value"):
                    if col in tbl.columns:
                        r[col.split("/")[0]] = row[col]
            wall = [r["wall_ms"] / 1000 for r in recs]
            tok = [(r.get("tokens") or {}) for r in recs]
            metrics = {
                "latency_p50_s": pct(wall, 50), "latency_p95_s": pct(wall, 95),
                "codex_s_mean": statistics.mean((r.get("codex_ms") or 0) / 1000 for r in recs),
                "mcp_s_mean": statistics.mean((r.get("mcp_ms") or 0) / 1000 for r in recs),
                "input_tokens_mean": statistics.mean(t.get("input_tokens", 0) for t in tok),
                "cached_input_tokens_mean": statistics.mean(t.get("cached_input_tokens", 0) for t in tok),
                "output_tokens_mean": statistics.mean(t.get("output_tokens", 0) for t in tok),
                "session_start_tokens_mean": statistics.mean(r.get("session_start_input_tokens") or 0 for r in recs),
                "mcp_calls_mean": statistics.mean(r.get("n_mcp_calls", 0) for r in recs),
            }
            for k in ("genie_agent_ms", "genie_sql_ms", "sql_total_ms", "genie_poll_gap_ms", "genie_window_ms"):
                v = [r[k] / 1000 for r in recs if r.get(k) is not None]
                if v:
                    metrics[k.replace("_ms", "_s_mean")] = statistics.mean(v)
            mlflow.log_metrics({k: v for k, v in metrics.items() if v is not None})
            flat = [{k: (json.dumps(v) if isinstance(v, (list, dict)) else v) for k, v in r.items()
                     if k not in ("rollout",)} for r in recs]
            mlflow.log_table({k: [row.get(k) for row in flat] for k in sorted({k for row in flat for k in row})},
                             artifact_file="results.json")
            mlflow.log_artifacts(str(scen_dir), artifact_path="raw")
            print(f"{s}: logged {len(recs)} runs · p95 {metrics['latency_p95_s']:.1f}s")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run"); r.add_argument("--scenario", required=True, choices=list(HOMES))
    r.add_argument("--tag", required=True); r.add_argument("--repeats", type=int, default=1)
    r.add_argument("--only", help="comma-separated question ids, e.g. q1,q3")
    r.add_argument("--ws-instructions", help="markdown file to upload as Genie One workspace instructions before the run")
    for name in ("enrich", "log"):
        sp = sub.add_parser(name); sp.add_argument("--tag", required=True)
        sp.add_argument("--scenarios", help="comma-separated subset, e.g. genie_one_tuned,agent_direct (default: all)")
    a = ap.parse_args()
    {"run": cmd_run, "enrich": cmd_enrich, "log": cmd_log}[a.cmd](a)


if __name__ == "__main__":
    main()
