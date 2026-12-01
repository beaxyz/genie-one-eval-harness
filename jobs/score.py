# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml>=6", "databricks-sdk>=0.50", "mlflow[databricks]>=3.4"]
# ///
"""Score: match the question sheet to Genie's answers, score them, and log one MLflow run per round.

Answers come from the re-run tool's files (~/.genie_one_eval/rerun/) and/or the collector's files
(UC volume or a local folder), joined with Genie's trace on response_id for the question, answer,
citations and Genie's time split.

    uv run jobs/score.py --sheet templates/question_sheet_trial.csv --round trial-baseline --rerun latest
    uv run jobs/score.py --round week1 --collector-local ~/.genie_one_eval/collector
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from genie_one_eval import config as C, scoring, traces  # noqa: E402

HOME = Path.home() / ".genie_one_eval"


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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--sheet", help="question sheet CSV (default: questions.sheet in config)")
    ap.add_argument("--round", help="label for this round / MLflow run name (default: rerun.round_name)")
    ap.add_argument("--rerun", help="'latest' for this round's newest re-run file, or a path")
    ap.add_argument("--collector-local", help="read collector files from this folder")
    ap.add_argument("--collector-volume", action="store_true", help="read collector files from collector.upload_to")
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
    if not answers:
        print("No answers found: pass --rerun latest and/or --collector-local / --collector-volume.")
        return 1

    # Join Genie's trace (question, answer, citations, time split) on response_id
    tr = {t["response_id"]: t for t in traces.fetch(cfg, [r["response_id"] for r in answers])}
    for r in answers:
        t = tr.get(r["response_id"], {})
        r.update({k: v for k, v in t.items() if v not in (None, "", [])})
        r.setdefault("question", t.get("question"))
        r["answer"] = t.get("answer") or r.get("answer_from_poll") or ""
        r["has_trace"] = bool(t)

    pairs, unmatched = scoring.match(sheet, answers)
    rows = []
    for row, ans in pairs:
        ok, why = scoring.number_check(row["expected_answer"], ans["answer"], tol)
        rows.append({**{k: v for k, v in ans.items() if k != "answer_from_poll"},
                     "sheet_index": row["sheet_index"], "sheet_question": row["question"],
                     "expected_answer": row["expected_answer"], "genie_agent_expected": row["genie_agent_expected"],
                     "number_match": ok, "number_detail": why})
    print(f"Round '{rnd}': {len(sheet)} sheet rows, {len(rows)} matched, {len(unmatched)} unmatched; "
          f"{sum(r['has_trace'] for r in rows)} with traces")

    if not a.no_mlflow:
        import mlflow
        from mlflow.entities import Feedback
        from mlflow.genai.scorers import Correctness, scorer

        os.environ.setdefault("DATABRICKS_CONFIG_PROFILE", C.get(cfg, "auth.databricks_profile"))
        mlflow.set_tracking_uri("databricks")
        mlflow.set_experiment(C.get(cfg, "results.mlflow_experiment"))
        judge = C.get(cfg, "scoring.judge_endpoint", required=False)
        correctness = Correctness(model=f"databricks:/{judge}") if judge else Correctness()

        @scorer
        def number_match(inputs, outputs, expectations):
            ok, why = scoring.number_check(expectations["expected_response"], outputs.get("response", ""), tol)
            return None if ok is None else Feedback(value=ok, rationale=why)

        # Per-question timings and counts as their own assessments, so the evaluation view shows them
        # beside correctness for every question (and MLflow averages them at the top).
        secs = lambda v: None if v is None else round(v / 1000, 1)

        def measures(r: dict) -> dict:
            m = {"genie_total_s": secs(r.get("genie_total_ms")), "search_plan_s": secs(r.get("search_plan_ms")),
                 "querying_s": secs(r.get("querying_ms")), "writing_s": secs(r.get("writing_ms")),
                 "e2e_s": secs(r.get("e2e_ms")), "app_before_genie_s": secs(r.get("app_before_genie_ms")),
                 "sql_count": r.get("trace_sql_count"), "used_memory": r.get("used_memory")}
            return {k: v for k, v in m.items() if v is not None}

        def _measure(name: str):
            def fn(outputs):
                v = (outputs.get("measures") or {}).get(name)
                return None if v is None else Feedback(value=v)
            fn.__name__ = name
            return scorer(fn)

        timing_scorers = [_measure(n) for n in ("genie_total_s", "search_plan_s", "querying_s", "writing_s",
                                                "e2e_s", "app_before_genie_s", "sql_count", "used_memory")]
        data = [{"inputs": {"question": r["sheet_question"]},
                 "outputs": {"response": r["answer"], "measures": measures(r)},
                 "expectations": {"expected_response": r["expected_answer"]}} for r in rows]
        with mlflow.start_run(run_name=rnd):
            sources = sorted({r.get("source", "") for r in rows})
            mlflow.log_params({"round": rnd, "sources": ",".join(sources), "sheet_rows": len(sheet),
                               "matched": len(rows), "number_tolerance_pct": tol})
            mlflow.set_tags({"round": rnd, "sources": ",".join(sources)})
            res = mlflow.genai.evaluate(data=data, scorers=[correctness, number_match, *timing_scorers])
            df = res.result_df
            for r, (_, d) in zip(rows, df.iterrows()):
                v = d.get("correctness/value")
                r["judge_correct"] = None if v is None else str(v).lower() in ("yes", "true")
                r["correct"] = r["number_match"] if r["number_match"] is not None else r["judge_correct"]
            metrics = scoring.summary(rows)
            mlflow.log_metrics(metrics)
            keep = ["sheet_index", "sheet_question", "expected_answer", "answer", "correct", "number_match",
                    "judge_correct", "number_detail", "genie_total_ms", "search_plan_ms", "querying_ms",
                    "writing_ms", "e2e_ms", "app_before_genie_ms", "used_memory", "trace_sql_count",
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
