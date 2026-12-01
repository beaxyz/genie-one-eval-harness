# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml>=6", "databricks-sdk>=0.50", "requests>=2.31"]
# ///
"""Re-run: ask every question in the sheet through Genie One's view_ask (the same calls the
ChatGPT/Codex app's panel makes), as the signed-in user, and record each answer's IDs, timings,
steps and memory use. Use it to compare curation rounds like for like (baseline, +certification, ...).

No app is involved, so there's no app-side time: Genie's own time comes from the traces.
Output stays on this machine (~/.genie_one_eval/rerun/), with Genie's answer text for scoring.

    uv run jobs/rerun.py --sheet templates/question_sheet_trial.csv --round baseline
    uv run jobs/rerun.py --round +certification --only 0,3      # sheet rows 0 and 3 only
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from genie_one_eval import applog, config as C, mcp, scoring  # noqa: E402

OUT_DIR = Path.home() / ".genie_one_eval" / "rerun"


def ask(g: mcp.GenieMcp, question: str, poll_s: float, timeout_s: float) -> dict:
    t0 = int(time.time() * 1000)
    started = g.call_tool("view_ask", {"question": question})
    body = started.get("structuredContent") or {}
    rid, cid = body.get("response_id"), body.get("conversation_id")
    if not rid:
        raise mcp.McpError("view_ask returned no response_id")
    status, res, polls = "in_progress", {}, 0
    while status not in ("completed", "failed", "cancelled") and time.time() * 1000 - t0 < timeout_s * 1000:
        time.sleep(poll_s)
        res = g.call_tool("view_poll_response", {"conversation_id": cid, "response_id": rid}, timeout=60)
        status = (res.get("structuredContent") or {}).get("status") or mcp.summarise_steps(res)["steps_status"]
        polls += 1
    steps = mcp.summarise_steps(res, t0)
    return {"response_id": rid, "conversation_id": cid, "genie_link": body.get("deep_link"),
            "genie_called_at_ms": t0, "genie_called_at": applog.iso(t0), "polls": polls,
            "answer_from_poll": mcp.final_answer(res), **steps}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--sheet", help="question sheet CSV (default: questions.sheet in config)")
    ap.add_argument("--round", help="label for this round (default: rerun.round_name in config)")
    ap.add_argument("--only", help="comma-separated sheet row numbers (0-based) to ask")
    a = ap.parse_args()
    try:
        cfg = C.load(a.config)
        sheet = scoring.load_sheet(C.read_text(cfg, a.sheet or C.get(cfg, "questions.sheet")))
        rnd = a.round or C.get(cfg, "rerun.round_name", required=False, default="baseline")
        poll_s = float(C.get(cfg, "rerun.poll_interval_s", required=False, default=1.5))
        timeout_s = float(C.get(cfg, "rerun.timeout_s", required=False, default=600))
        repeats = int(C.get(cfg, "rerun.repeats", required=False, default=1))
    except C.ConfigError as err:
        print(f"Config problem: {err}", file=sys.stderr)
        return 2
    if a.only:
        keep = {int(x) for x in a.only.split(",")}
        sheet = [r for r in sheet if r["sheet_index"] in keep]

    from databricks.sdk import WorkspaceClient
    user = WorkspaceClient(profile=C.get(cfg, "auth.databricks_profile")).current_user.me().user_name
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    out = OUT_DIR / f"{rnd.replace('/', '_')}_{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.jsonl"
    print(f"Round '{rnd}': {len(sheet)} questions x {repeats} as {user} -> {out}")
    with mcp.GenieMcp(cfg) as g, out.open("w") as fh:
        for rep in range(repeats):
            for row in sheet:
                try:
                    rec = ask(g, row["question"], poll_s, timeout_s)
                except mcp.McpError as err:
                    rec = {"error": str(err)[:200]}
                rec.update({"source": "rerun", "round": rnd, "repeat": rep, "tester": user,
                            "sheet_index": row["sheet_index"], "question": row["question"]})
                fh.write(json.dumps(rec, default=str) + "\n")
                fh.flush()
                fin = rec.get("final_answer_after_call_ms")
                print(f"  [{row['sheet_index']:>2}] {(fin or 0) / 1000:5.1f}s  memory={rec.get('used_memory')}  "
                      f"sql={rec.get('sql_count')}  {row['question'][:60]}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
