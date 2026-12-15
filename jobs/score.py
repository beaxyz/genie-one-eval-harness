# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml>=6", "databricks-sdk>=0.50", "mlflow[databricks]>=3.4"]
# ///
"""Score: match the question sheet to Genie's answers, score them, and log one MLflow run per round.

Answers come from the re-run tool's files (~/.genie_one_eval/rerun/) and/or the collector's files
(UC volume or a local folder), joined with Genie's trace on response_id for the question, answer,
citations and Genie's time split.

With --all-traces, every Genie answer in the trace window is used as an answer source — no
collector or re-run needed.  Sheet rows are matched to answers by genie_link or question text.
This lets testers ask questions in any interface (browser or app) without installing anything;
only the organiser runs this script.

    uv run jobs/score.py --sheet my_questions.csv --round baseline --rerun latest
    uv run jobs/score.py --round week1 --collector-local ~/.genie_one_eval/collector
    uv run jobs/score.py --round week1 --all-traces
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from genie_one_eval import config as C, scoring, traces  # noqa: E402

HOME = Path.home() / ".genie_one_eval"
APP_SPAN = "codex → genie"
METRICS = ("genie_total_s", "search_plan_s", "querying_s", "writing_s", "e2e_s", "codex_to_genie_s",
           "sql_count", "used_memory")


def trace_metrics(trace) -> dict:
    """Timing / count / memory metrics read from a question's trace spans: the documented pattern for
    code-based scorers (docs.databricks.com/aws/en/mlflow3/genai/eval-monitor/code-based-scorer-examples)."""
    if trace is None or trace.data is None:
        return {}
    spans = trace.data.spans
    named = lambda n: [s for s in spans if s.name == n]
    secs = lambda ss: round(sum(s.end_time_ns - s.start_time_ns for s in ss) / 1e9, 1) if ss else None
    genie, app = named("Genie One"), named(APP_SPAN)
    tools = [s for s in spans if s.name in ("SQL query", "Genie agent call")]
    roots = [s for s in spans if not s.parent_id]
    m = {
        "genie_total_s": secs(genie),
        "search_plan_s": secs(named("search & plan")),
        "querying_s": round((max(s.end_time_ns for s in tools) - min(s.start_time_ns for s in tools)) / 1e9, 1) if tools else None,
        "writing_s": secs(named("writing answer")),
        "codex_to_genie_s": secs(app),
        "e2e_s": secs(roots) if app else None,           # message sent -> Genie's answer (app answers only)
        "sql_count": len(named("SQL query")) if genie else None,
        "used_memory": genie[0].get_attribute("used_memory") if genie else None,
    }
    return {k: v for k, v in m.items() if v is not None}


def rerun_rows(spec: str | None, rnd: str) -> list[dict]:
    if not spec:
        return []
    folder = HOME / "rerun"
    if spec == "latest":
        files = sorted(folder.glob(f"{rnd.replace('/', '_')}_*.jsonl"))
        files = files[-1:] if files else []
    else:
        files = [Path(spec).expanduser()]
    return [json.loads(l) for f in files for l in f.read_text().splitlines() if l.strip()]


def collector_rows(cfg: dict, local: str | None, use_volume: bool) -> list[dict]:
    if local:
        texts = [p.read_text() for p in sorted(Path(local).expanduser().glob("*.jsonl"))]
    elif use_volume:
        from databricks.sdk import WorkspaceClient
        w = WorkspaceClient(profile=C.get(cfg, "auth.databricks_profile"))
        folder = C.get(cfg, "collector.upload_to").rstrip("/")
        texts = [w.files.download(f.path).contents.read().decode()
                 for f in w.files.list_directory_contents(folder) if f.path.endswith(".jsonl")]
    else:
        return []
    latest: dict[str, dict] = {}
    for r in (json.loads(l) for t in texts for l in t.splitlines() if l.strip()):
        rid = r.get("response_id")
        if rid and (rid not in latest or r.get("collected_at", "") > latest[rid].get("collected_at", "")):
            latest[rid] = {**r, "source": "app"}
    return list(latest.values())


def build_trace(client, exp_id: str, run_id: str, r: dict, spans: list[dict], outputs: dict, tags: dict) -> str:
    """One MLflow trace per question with Genie's real timeline (times from Genie's own trace):
      root = the whole wait (app: message sent -> Genie's answer; re-run: Genie's total)
        codex → genie                        (app answers only)
        Genie One
          search & plan -> each SQL query / Genie agent call -> writing answer"""
    root_g = next((s for s in spans if s["name"] == traces.ROOT_SPAN), None)
    tools = [s for s in spans if s["name"].startswith("execute_tool")]
    g0, g1 = (root_g["start_ns"], root_g["end_ns"]) if root_g else (None, None)
    sent = r.get("sent_at_ms")
    called = r.get("genie_called_at_ms")
    fin = r.get("final_answer_after_call_ms")
    ns = lambda ms: int(ms * 1_000_000)
    start = ns(sent) if sent else (g0 or (ns(called) if called else None))
    end = max(x for x in [g1, ns(called + fin) if (called and fin is not None) else None, start] if x)
    root = client.start_trace(name="question", span_type="AGENT", inputs={"question": r["sheet_question"]},
                              experiment_id=exp_id, run_id=run_id, start_time_ns=start, tags=tags)
    tid, rid = root.trace_id, root.span_id
    if sent and called:
        s = client.start_span(APP_SPAN, tid, rid, span_type="CHAIN", start_time_ns=ns(sent))
        client.end_span(tid, s.span_id, end_time_ns=ns(called))
    if root_g:
        attrs = {"response_id": r.get("response_id"), "channel": r.get("channel")}
        if r.get("used_memory") is not None:
            attrs["used_memory"] = bool(r["used_memory"])     # from Genie's step list (not in Genie's trace)
        g = client.start_span("Genie One", tid, rid, span_type="AGENT", start_time_ns=g0, attributes=attrs)
        first = tools[0]["start_ns"] if tools else g1
        last = max((t["end_ns"] for t in tools), default=g1)
        sp = client.start_span("search & plan", tid, g.span_id, span_type="RETRIEVER", start_time_ns=g0)
        client.end_span(tid, sp.span_id, end_time_ns=first)
        for t in tools:
            is_sql = t["name"] == "execute_tool execute_sql_query"
            name = "SQL query" if is_sql else ("Genie agent call" if "ask_genie_space" in t["name"]
                                               else t["name"].replace("execute_tool ", ""))
            x = client.start_span(name, tid, g.span_id, span_type="TOOL", start_time_ns=t["start_ns"],
                                  inputs={"query": t["query"]} if t.get("query") else None)
            client.end_span(tid, x.span_id, end_time_ns=t["end_ns"])
        wr = client.start_span("writing answer", tid, g.span_id, span_type="LLM", start_time_ns=last)
        client.end_span(tid, wr.span_id, end_time_ns=g1)
        client.end_span(tid, g.span_id, end_time_ns=g1)
    client.end_trace(tid, outputs=outputs, end_time_ns=end)
    return tid


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--sheet", help="question sheet CSV (default: questions.sheet in config)")
    ap.add_argument("--round", help="label for this round / MLflow run name (default: rerun.round_name)")
    ap.add_argument("--rerun", help="'latest' for this round's newest re-run file, or a path")
    ap.add_argument("--collector-local", help="read collector files from this folder")
    ap.add_argument("--collector-volume", action="store_true", help="read collector files from collector.upload_to")
    ap.add_argument("--all-traces", action="store_true",
                    help="use every Genie answer in the trace window (traces.lookback_days) as the answer source; "
                         "no collector or re-run needed. Sheet rows are matched by genie_link or question text")
    ap.add_argument("--no-mlflow", action="store_true", help="print the scores only")
    a = ap.parse_args()
    try:
        cfg = C.load(a.config)
        rnd = a.round or C.get(cfg, "rerun.round_name", required=False, default="baseline")
        sheet = scoring.load_sheet(C.read_text(cfg, a.sheet or C.get(cfg, "questions.sheet")))
        tol = float(C.get(cfg, "scoring.number_tolerance_pct", required=False, default=1.0))
    except C.ConfigError as err:
        print(f"Config problem: {err}", file=sys.stderr)
        return 2

    answers = [r for r in rerun_rows(a.rerun, rnd) if r.get("response_id")]
    answers += collector_rows(cfg, a.collector_local, a.collector_volume)

    if a.all_traces:
        # Pull every Genie answer in the trace window; no collector or re-run needed.
        trace_rows = traces.fetch(cfg, None, None)
        existing_ids = {r.get("response_id") for r in answers}
        for t in trace_rows:
            if t["response_id"] not in existing_ids:
                t["source"] = "trace"
                answers.append(t)

    if not answers:
        print("No answers found: pass --rerun latest, --collector-local/--collector-volume, or --all-traces.")
        return 1

    # Join Genie's trace (question, answer, citations, time split) on response_id.
    # --all-traces rows already come from the trace table with question/answer populated;
    # collector/re-run rows only have response_id, so fetch their traces by ID.
    need_trace = [r for r in answers if not r.get("question")]
    if need_trace:
        tr = {t["response_id"]: t for t in traces.fetch(cfg, [r["response_id"] for r in need_trace])}
    else:
        tr = {}
    for r in answers:
        t = tr.get(r["response_id"], {})
        r.update({k: v for k, v in t.items() if v not in (None, "", [])})
        r.setdefault("question", t.get("question"))
        r["answer"] = t.get("answer") or r.get("answer_from_poll") or r.get("answer") or ""
        r["has_trace"] = bool(t) or bool(r.get("genie_total_ms"))

    pairs, unmatched = scoring.match(sheet, answers)
    rows = []
    for row, ans in pairs:
        if row["expected_answer"]:
            ok, why = scoring.number_check(row["expected_answer"], ans["answer"], tol)
        else:
            ok, why = None, "no expected answer"
        rows.append({**{k: v for k, v in ans.items() if k != "answer_from_poll"},
                     "sheet_index": row["sheet_index"], "sheet_question": row["question"],
                     "expected_answer": row["expected_answer"], "genie_agent_expected": row["genie_agent_expected"],
                     "number_match": ok, "number_detail": why})
    print(f"Round '{rnd}': {len(sheet)} sheet rows, {len(rows)} matched, {len(unmatched)} unmatched; "
          f"{sum(r['has_trace'] for r in rows)} with traces")

    if not a.no_mlflow:
        import mlflow
        from mlflow.entities import AssessmentSource, Feedback, Trace
        from mlflow.genai.judges import is_correct
        from mlflow.genai.scorers import scorer

        os.environ.setdefault("DATABRICKS_CONFIG_PROFILE", C.get(cfg, "auth.databricks_profile"))
        mlflow.set_tracking_uri("databricks")
        mlflow.set_experiment(C.get(cfg, "results.mlflow_experiment"))
        judge = C.get(cfg, "scoring.judge_endpoint", required=False)

        @scorer
        def correctness(inputs, outputs, expectations):
            exp = ((expectations or {}).get("expected_response") or "").strip()
            if not exp:
                return None
            return is_correct(request=(inputs or {}).get("question", ""),
                              response=(outputs or {}).get("response", ""),
                              expected_response=exp, name="correctness",
                              **({"model": f"databricks:/{judge}"} if judge else {}))

        @scorer
        def number_match(outputs, expectations):
            exp = ((expectations or {}).get("expected_response") or "").strip()
            if not exp:
                return None
            ok, why = scoring.number_check(exp, (outputs or {}).get("response", ""), tol)
            return None if ok is None else Feedback(value=ok, rationale=why)

        # One scorer per metric, each reading its value from the question's trace (numbers, not pass/fail).
        def _metric(name: str):
            def fn(trace):
                v = trace_metrics(trace).get(name)
                return None if v is None else Feedback(value=v)
            fn.__name__ = name
            return scorer(fn)

        metric_scorers = [_metric(n) for n in METRICS]
        code_source = AssessmentSource(source_type="CODE", source_id="genie-one-eval")

        # Capture MLflow's warnings during the run, to see why any results fail to save.
        warnings_seen: list[str] = []

        class _Catch(logging.Handler):
            def emit(self, rec):
                warnings_seen.append(rec.getMessage())

        catcher = _Catch(level=logging.WARNING)
        logging.getLogger("mlflow").addHandler(catcher)
        spans_by = traces.timeline(cfg, [r["response_id"] for r in rows])
        client = mlflow.MlflowClient()
        with mlflow.start_run(run_name=rnd) as run:
            # One trace per question with Genie's real timeline; the evaluation runs on these traces.
            built = []
            for r in rows:
                outputs = {"response": r["answer"]}
                tid = build_trace(client, run.info.experiment_id, run.info.run_id, r,
                                  spans_by.get(r["response_id"], []), outputs,
                                  {"round": rnd, "source": str(r.get("source", "")), "sheet_index": str(r["sheet_index"])})
                built.append((r, tid, outputs))
            # Traces upload in the background: flush, then read each back (with a short retry).
            if hasattr(mlflow, "flush_trace_async_logging"):
                mlflow.flush_trace_async_logging()
            data = []
            for r, tid, outputs in built:
                tr = None
                for _ in range(10):
                    tr = mlflow.get_trace(tid)
                    if tr is not None:
                        break
                    time.sleep(2)
                row = {"inputs": {"question": r["sheet_question"]}, "outputs": outputs}
                if r["expected_answer"]:
                    row["expectations"] = {"expected_response": r["expected_answer"]}
                if tr is not None:
                    row["trace"] = tr
                data.append(row)
            if any("trace" not in d for d in data):
                print("Some traces weren't readable yet; those rows are evaluated without their timeline.")
                for d in data:
                    d.pop("trace", None)
            sources = sorted({r.get("source", "") for r in rows})
            mlflow.log_params({"round": rnd, "sources": ",".join(sources), "sheet_rows": len(sheet),
                               "matched": len(rows), "number_tolerance_pct": tol})
            mlflow.set_tags({"round": rnd, "sources": ",".join(sources)})
            res = mlflow.genai.evaluate(data=data, scorers=[correctness, number_match, *metric_scorers])
            logging.getLogger("mlflow").removeHandler(catcher)

            # Line results up by the sheet row tagged on each trace, not by position (MLflow scores
            # rows in parallel and evaluates its own copy of each trace).
            by_idx = {r["sheet_index"]: r for r in rows}
            to_bool = lambda v: None if (v is None or v != v) else str(v).lower() in ("yes", "true")
            df = res.result_df if res.result_df is not None else []
            for _, d in (df.iterrows() if len(df) else []):
                tr = d.get("trace")
                if isinstance(tr, str):                       # the results table holds traces as JSON text
                    tr = Trace.from_json(tr)
                idx = ((tr.info.tags or {}) if tr is not None else {}).get("sheet_index")
                r = by_idx.get(int(idx)) if idx is not None else None
                if r is not None:
                    r["eval_trace_id"] = d.get("trace_id")
                    r["judge_correct"] = to_bool(d.get("correctness/value")) if r["expected_answer"] else None

            # Check every evaluated trace has all its values; re-save any that didn't land.
            # (Flush and pause first, so values still being saved in the background aren't mistaken for missing.)
            if hasattr(mlflow, "flush_trace_async_logging"):
                mlflow.flush_trace_async_logging()
            time.sleep(10)
            repaired: list[str] = []
            for r, tid, _ in built:
                target = r.get("eval_trace_id") or tid
                t = None
                for _ in range(5):
                    t = mlflow.get_trace(target)
                    if t is not None:
                        break
                    time.sleep(2)
                have = {a.name for a in ((t.info.assessments or []) if t is not None else [])}
                fixed = []
                if r["expected_answer"] and "expected_response" not in have:
                    mlflow.log_expectation(trace_id=target, name="expected_response", value=r["expected_answer"])
                    fixed.append("expected_response")
                if r["expected_answer"]:
                    ok, why = scoring.number_check(r["expected_answer"], r["answer"], tol)
                    if ok is not None and "number_match" not in have:
                        mlflow.log_feedback(trace_id=target, name="number_match", value=ok, rationale=why, source=code_source)
                        fixed.append("number_match")
                for name, val in trace_metrics(t).items():
                    if name not in have:
                        mlflow.log_feedback(trace_id=target, name=name, value=val, source=code_source)
                        fixed.append(name)
                if r["expected_answer"] and "correctness" not in have:
                    fb = is_correct(request=r["sheet_question"], response=r["answer"],
                                    expected_response=r["expected_answer"], name="correctness",
                                    **({"model": f"databricks:/{judge}"} if judge else {}))
                    mlflow.log_feedback(trace_id=target, name="correctness", value=fb.value, rationale=fb.rationale,
                                        source=AssessmentSource(source_type="LLM_JUDGE", source_id="is_correct"))
                    r["judge_correct"] = to_bool(fb.value)
                    fixed.append("correctness")
                if fixed:
                    repaired.append(f"[{r['sheet_index']}] {', '.join(fixed)}")
            for r in rows:
                r["correct"] = (r["number_match"] if r["number_match"] is not None else r.get("judge_correct")) if r["expected_answer"] else None
            if repaired:
                print(f"Re-saved values MLflow had dropped on {len(repaired)} questions: " + "; ".join(repaired))
            if warnings_seen:
                uniq = list(dict.fromkeys(w[:200] for w in warnings_seen))
                print(f"MLflow warnings during the run ({len(warnings_seen)}): " + " | ".join(uniq[:5]))
            metrics = scoring.summary(rows)
            mlflow.log_metrics(metrics)
            keep = ["sheet_index", "sheet_question", "expected_answer", "answer", "correct", "number_match",
                    "judge_correct", "number_detail", "genie_total_ms", "search_plan_ms", "querying_ms",
                    "writing_ms", "e2e_ms", "codex_to_genie_ms", "used_memory", "trace_sql_count",
                    "trace_agent_calls", "genie_agent_expected", "channel", "source", "tester", "response_id",
                    "genie_link"]
            mlflow.log_table({k: [json.dumps(r.get(k)) if isinstance(r.get(k), (list, dict)) else r.get(k) for r in rows]
                              for k in keep}, artifact_file="scores.json")
            run_id = mlflow.active_run().info.run_id
        print(f"Logged MLflow run '{rnd}' ({run_id}) to {C.get(cfg, 'results.mlflow_experiment')}")
    else:
        for r in rows:
            r["correct"] = r["number_match"]
        metrics = scoring.summary(rows)

    out = HOME / "scores" / f"{rnd.replace('/', '_')}_{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.jsonl"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("".join(json.dumps(r, default=str) + "\n" for r in rows))
    print(json.dumps(metrics, indent=1))
    for r in rows:
        mark = {True: "✓", False: "✗", None: "?"}[r.get("correct")]
        print(f"  {mark} [{r['sheet_index']:>2}] genie {(r.get('genie_total_ms') or 0) / 1000:5.1f}s  "
              f"memory={r.get('used_memory')}  {r['sheet_question'][:55]}")
    for u in unmatched:
        print(f"  - unmatched [{u['sheet_index']}] {u['question'][:60]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
