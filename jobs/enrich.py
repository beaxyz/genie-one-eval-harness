# /// script
# requires-python = ">=3.10"
# dependencies = ["pyyaml>=6", "databricks-sdk>=0.50"]
# ///
"""Enrich: join the collector's rows (app timings, memory, steps) with Genie's trace (question,
answer, citations, Genie's time split), on response_id.

Reads the collector files from the UC volume in config (collector.upload_to), or a local folder.
Writes one JSONL row per Genie answer. Runs on a laptop now; the same code runs as a Databricks job.

    uv run jobs/enrich.py --config config.yml                       # collector files from the UC volume
    uv run jobs/enrich.py --local ~/.genie_one_eval/collector       # collector files from a local folder
    uv run jobs/enrich.py --all-traces --days 7                     # every Genie answer in the window, collector or not
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from genie_one_eval import config as C, traces  # noqa: E402

OUT_DIR = Path.home() / ".genie_one_eval" / "enriched"


def collector_rows(cfg: dict, local: str | None) -> list[dict]:
    texts: list[str] = []
    if local:
        texts = [p.read_text() for p in sorted(Path(local).expanduser().glob("*.jsonl"))]
    else:
        from databricks.sdk import WorkspaceClient
        w = WorkspaceClient(profile=C.get(cfg, "auth.databricks_profile"))
        folder = C.get(cfg, "collector.upload_to").rstrip("/")
        for f in w.files.list_directory_contents(folder):
            if f.path.endswith(".jsonl"):
                texts.append(w.files.download(f.path).contents.read().decode())
    rows = [json.loads(l) for t in texts for l in t.splitlines() if l.strip()]
    latest: dict[str, dict] = {}                 # one row per response, the latest collection wins
    for r in rows:
        rid = r.get("response_id")
        if rid and (rid not in latest or r.get("collected_at", "") > latest[rid].get("collected_at", "")):
            latest[rid] = r
    return list(latest.values())


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config")
    ap.add_argument("--local", help="read collector files from this folder instead of the UC volume")
    ap.add_argument("--all-traces", action="store_true", help="every Genie answer in the window, with or without collector rows")
    ap.add_argument("--days", type=int, help="trace window in days (default traces.lookback_days)")
    a = ap.parse_args()
    try:
        cfg = C.load(a.config)
        app = collector_rows(cfg, a.local)
        ids = None if a.all_traces else [r["response_id"] for r in app]
        if ids is not None and not ids:
            print("No collector rows found.")
            return 0
        tr = traces.fetch(cfg, ids, a.days)
    except C.ConfigError as err:
        print(f"Config problem: {err}", file=sys.stderr)
        return 2

    by_id = {r["response_id"]: r for r in app}
    out = []
    for t in tr:
        row = {**t, **{k: v for k, v in by_id.get(t["response_id"], {}).items() if v is not None},
               "has_app_timings": t["response_id"] in by_id}
        out.append(row)
    missing = [rid for rid in by_id if rid not in {t["response_id"] for t in tr}]

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"enriched_{datetime.now(timezone.utc):%Y%m%dT%H%M%S}.jsonl"
    path.write_text("".join(json.dumps(r, default=str) + "\n" for r in out))
    print(f"{len(out)} Genie answers ({sum(r['has_app_timings'] for r in out)} with app timings) -> {path}")
    if missing:
        print(f"{len(missing)} collector rows have no trace yet (traces can lag a few minutes, or the window is too short)")
    for r in out[:10]:
        print(f"  {r['response_id'][:8]}  {r['channel']:<24} genie {r['genie_total_ms'] or 0:>6} ms  "
              f"e2e {r.get('e2e_ms') or '-':>6}  sql {r['trace_sql_count']}  memory {r.get('used_memory', '-')}  "
              f"{(r['question'] or '')[:40]!r}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
