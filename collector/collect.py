# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml>=6", "databricks-sdk>=0.50", "requests>=2.31"]
# ///
"""Collector: run on a tester's laptop after testing (end of each day is best).

1. Reads the ChatGPT/Codex app's local session logs for Genie One calls (timings + IDs only).
2. For each Genie response, asks Genie One for its step list (as the tester), to record whether
   Genie used memory, how many SQL queries it ran and when the first step / final answer came.
3. Writes one row per Genie call to a local JSONL file and uploads it to the UC volume in config.

Nothing from the chat (questions, answers, SQL, Genie's text) is written: Genie's answer and
citations are read later from the Genie trace table, joined on response_id.

    uv run collector/collect.py                    # last 7 days, fetch steps, upload
    uv run collector/collect.py --since 2026-12-01 --no-upload
    uv run collector/collect.py --config my_config.yml --no-steps
"""
from __future__ import annotations

import argparse
import io
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from genie_one_eval import applog, config as C, mcp  # noqa: E402

OUT_DIR = Path.home() / ".genie_one_eval" / "collector"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", help="path to config.yml (default: the repo's)")
    ap.add_argument("--since", help="only logs changed since this date (YYYY-MM-DD); default 7 days ago")
    ap.add_argument("--no-steps", action="store_true", help="skip fetching Genie's step list (memory, SQL count)")
    ap.add_argument("--no-upload", action="store_true", help="write the local file only")
    a = ap.parse_args()

    try:
        cfg = C.load(a.config)
        sessions = C.get(cfg, "collector.sessions_dir", required=False, default="~/.codex/sessions")
        originators = C.get(cfg, "collector.originators", required=False, default=["codex_work_desktop"])
        profile = C.get(cfg, "auth.databricks_profile")
        upload_to = None if a.no_upload else C.get(cfg, "collector.upload_to").rstrip("/")
    except C.ConfigError as err:
        print(f"Config problem: {err}", file=sys.stderr)
        return 2

    since = (datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since
             else datetime.now(timezone.utc) - timedelta(days=7))
    files = applog.rollout_files(str(Path(sessions).expanduser()), since)
    rows = [r for f in files for r in applog.genie_calls(f, originators)]
    rows = [r for r in rows if r.get("response_id")]
    print(f"{len(files)} session logs since {since.date()}, {len(rows)} Genie calls")
    if not rows:
        return 0

    from databricks.sdk import WorkspaceClient
    w = WorkspaceClient(profile=profile)
    tester = w.current_user.me().user_name

    if not a.no_steps:
        try:
            with mcp.GenieMcp(cfg) as g:
                for r in rows:
                    try:
                        r.update(mcp.fetch_steps(g, r["conversation_id"], r["response_id"], r["genie_called_at_ms"]))
                    except mcp.McpError as err:
                        r["steps_error"] = str(err)[:200]
        except (mcp.McpError, C.ConfigError, OSError) as err:
            print(f"Couldn't fetch Genie's steps ({err}); writing timings only.", file=sys.stderr)

    now = datetime.now(timezone.utc)
    for r in rows:
        # End to end: message sent -> Genie's final answer (the panel shows it within ~1.5s of that)
        fin, called, sent = r.get("final_answer_after_call_ms"), r.get("genie_called_at_ms"), r.get("sent_at_ms")
        r["e2e_ms"] = (called + fin - sent) if (fin is not None and called and sent) else None
        r["tester"] = tester
        r["collected_at"] = now.isoformat()
        for k in ("sent_at_ms", "genie_called_at_ms", "genie_call_returned_at_ms", "turn_ended_at_ms"):
            r[k.replace("_ms", "")] = applog.iso(r.get(k))

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{tester.split('@')[0]}_{now:%Y%m%dT%H%M%S}.jsonl"
    body = "".join(json.dumps(r, default=str) + "\n" for r in rows)
    local = OUT_DIR / name
    local.write_text(body)
    print(f"Wrote {len(rows)} rows to {local}")

    if upload_to:
        dest = f"{upload_to}/{name}"
        w.files.upload(dest, io.BytesIO(body.encode()), overwrite=True)
        print(f"Uploaded to {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
