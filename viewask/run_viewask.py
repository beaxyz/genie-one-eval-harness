"""Emulate the ChatGPT app's view_ask path for each question: call view_ask (what the model does),
then poll view_poll_response every 1.5s (what the panel does). Records the answer, every Genie step
with timestamps, the SQL + results, and timings. Usage: python run_viewask.py <tag> [qids]"""
import json, sys, time, re, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from mcp_client import Client
ROOT = pathlib.Path(__file__).resolve().parent.parent
tag = sys.argv[1]; only = set(sys.argv[2].split(",")) if len(sys.argv) > 2 else None
out = ROOT / "results" / tag / "view_ask"; out.mkdir(parents=True, exist_ok=True)
Q = [q for q in json.load(open(ROOT / "questions.json")) if not only or q["id"] in only]

def parse_poll(p):
    txt = p["result"]["content"][0]["text"]; j = json.loads(txt)
    items = [json.loads(x) if isinstance(x, str) else x for x in (j.get("items_json") or [])]
    return j.get("status"), items, j

def summarise(items, t_ask):
    steps, sql, answer = [], [], ""
    for it in items:
        t = (it.get("created_at") or 0) - t_ask
        if it["type"] == "function_call":
            a = json.loads(it.get("arguments") or "{}")
            steps.append({"at_s": round(t, 1), "step": it["name"], "detail": (a.get("query") or a.get("keywords") or "")})
            if it["name"] == "execute_sql_query": sql.append({"at_s": round(t, 1), "sql": a.get("query")})
        elif it["type"] == "function_call_output":
            steps.append({"at_s": round(t, 1), "step": "result", "detail": (it.get("output") or "")[:300]})
        elif it["type"] == "message":
            text = "".join(c.get("text", "") for c in it.get("content", []))
            kind = (it.get("metadata") or {}).get("ui_type") or "message"
            steps.append({"at_s": round(t, 1), "step": kind, "detail": text[:300]})
            if kind != "THOUGHT": answer = text
    return steps, sql, answer

c = Client()
rows = []
for q in Q:
    t0 = time.time()
    r = c.call("tools/call", {"name": "view_ask", "arguments": {"question": q["question"]}}, timeout=120)
    sc = r["result"].get("structuredContent") or {}
    cid, rid = sc["conversation_id"], sc["response_id"]
    t_ask = time.time()
    first_step = None; polls = 0; status = "in_progress"; items = []; j = {}
    while time.time() - t0 < 600:
        time.sleep(1.5)
        status, items, j = parse_poll(c.call("tools/call", {"name": "view_poll_response",
                                     "arguments": {"conversation_id": cid, "response_id": rid}}, timeout=60))
        polls += 1
        if items and first_step is None: first_step = time.time() - t0
        if status != "in_progress": break
    total = time.time() - t0
    steps, sql, answer = summarise(items, t_ask)
    row = {"qid": q["id"], "set": q.get("set"), "question": q["question"], "status": status,
           "view_ask_s": round(t_ask - t0, 1), "first_step_s": round(first_step or 0, 1), "total_s": round(total, 1),
           "polls": polls, "n_sql": len(sql), "response_id": rid, "conversation_id": cid,
           "used_memory": any(s["step"] == "episode_fetch" for s in steps), "answer": answer}
    rows.append(row)
    json.dump({"row": row, "steps": steps, "sql": sql, "raw": j}, open(out / f"{q['id']}.json", "w"), indent=1)
    (out / f"{q['id']}.answer.md").write_text(answer)
    print(f"{q['id']}: {row['total_s']}s total, first step {row['first_step_s']}s, {row['n_sql']} SQL, memory={row['used_memory']}", flush=True)
c.close()
with open(out / "runs.jsonl", "w") as f:
    for r in rows: f.write(json.dumps(r) + "\n")
print("->", out)
