"""Question sheet -> matched Genie answers -> scores and summary metrics.

Matching a sheet row to a Genie answer, in order:
  1. the row was asked by the re-run tool (it carries the sheet row's index)
  2. the row's Genie link (its conversation ID), then the closest question in that conversation
  3. the closest question text among all answers (similarity >= 0.75), earliest ask first
     (a tester's first ask is the clean one: later asks may use Genie's memory)

Scoring each matched answer:
  - number check: the key numbers of the expected answer (those before any '(' or ';', years left out)
    must all appear in Genie's answer, within scoring.number_tolerance_pct
  - an MLflow Correctness judge against the expected answer (all rows)
  - correct = the number check where the expected answer has key numbers, otherwise the judge
"""
from __future__ import annotations

import csv
import io
import re
import statistics
from difflib import SequenceMatcher

THREAD = re.compile(r"/threads/([0-9a-f]{32})")
NUM = re.compile(r"(?<![\w.])(-?\d[\d,]*(?:\.\d+)?)\s*(%?)")


def load_sheet(text: str) -> list[dict]:
    rows = []
    for i, r in enumerate(csv.DictReader(io.StringIO(text))):
        q = (r.get("question") or "").strip()
        if not q or q.lower().startswith("(example)"):
            continue
        link = (r.get("genie_link") or "").strip()
        m = THREAD.search(link)
        rows.append({
            "sheet_index": i,
            "question": q,
            "expected_answer": (r.get("expected_answer") or "").strip(),
            "genie_link": link,
            "link_conversation_id": m.group(1) if m else None,
            "genie_agent_expected": (r.get("genie_agent_expected") or "").strip().upper() == "Y",
        })
    return rows


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", (s or "").lower()).strip()


def _sim(a: str, b: str) -> float:
    return SequenceMatcher(None, _norm(a), _norm(b)).ratio()


def match(sheet: list[dict], answers: list[dict], min_sim: float = 0.75) -> tuple[list[tuple[dict, dict]], list[dict]]:
    """Pairs (sheet row, answer) and the sheet rows left unmatched. Each answer is used once."""
    used: set[str] = set()
    pairs, unmatched = [], []
    ordered = sorted(answers, key=lambda a: str(a.get("asked_at") or a.get("sent_at") or ""))
    for row in sheet:
        pick = None
        by_index = [a for a in ordered if a.get("sheet_index") == row["sheet_index"] and a["response_id"] not in used]
        if by_index:
            pick = by_index[0]
        elif row["link_conversation_id"]:
            conv = [a for a in ordered if a.get("conversation_id") == row["link_conversation_id"] and a["response_id"] not in used]
            if conv:
                pick = max(conv, key=lambda a: _sim(row["question"], a.get("question") or ""))
        if pick is None:
            cands = [(a, _sim(row["question"], a.get("question") or "")) for a in ordered if a["response_id"] not in used]
            cands = [c for c in cands if c[1] >= min_sim]
            if cands:
                best = max(s for _, s in cands)
                pick = next(a for a, s in cands if s >= best - 0.02)     # earliest among the best matches
        if pick is None:
            unmatched.append(row)
        else:
            used.add(pick["response_id"])
            pairs.append((row, pick))
    return pairs, unmatched


def _numbers(text: str, *, drop_years: bool) -> list[float]:
    out = []
    for m in NUM.finditer(text or ""):
        raw, pct = m.group(1), m.group(2)
        try:
            v = float(raw.replace(",", ""))
        except ValueError:
            continue
        if drop_years and not pct and "," not in raw and "." not in raw and 1990 <= v <= 2100:
            continue
        out.append(abs(v))
    return out


APPROX = re.compile(r"(about|around|approx\.?|approximately|roughly|~)\s*$", re.I)


def _key_numbers_with_tol(expected: str) -> list[tuple[float, float]]:
    """Headline numbers (before the first '(' or ';', years left out), each with an extra absolute
    tolerance: one unit in its last digit when the expected answer says 'about' / '~' before it."""
    head = re.split(r"[(;]", expected, maxsplit=1)[0]
    out = []
    for m in NUM.finditer(head):
        raw, pct = m.group(1), m.group(2)
        try:
            v = abs(float(raw.replace(",", "")))
        except ValueError:
            continue
        if not pct and "," not in raw and "." not in raw and 1990 <= v <= 2100:
            continue
        unit = 10 ** -len(raw.split(".")[1]) if "." in raw else 1.0
        if APPROX.search(head[: m.start()]):
            out.append((v, unit))              # 'about X': one unit in the last digit, or the % tolerance
        elif "." not in raw and not pct:
            out.append((v, -1.0))              # a whole count: must match exactly
        else:
            out.append((v, 0.0))               # a decimal or a rate: the % tolerance
    return out


def key_numbers(expected: str) -> list[float]:
    """The headline numbers of an expected answer: those before the first '(' or ';', years left out."""
    return [v for v, _ in _key_numbers_with_tol(expected)]


def number_check(expected: str, answer: str, tol_pct: float) -> tuple[bool | None, str]:
    keyed = _key_numbers_with_tol(expected)
    keys = [k for k, _ in keyed]
    if not keys:
        return None, "no key numbers in the expected answer: judged by the LLM judge"
    got = _numbers(answer, drop_years=False)
    tol = lambda k, extra: 1e-9 if extra < 0 else max(abs(k) * tol_pct / 100, extra + 1e-9)
    found = [k for k, extra in keyed if any(abs(g - k) <= tol(k, extra) for g in got)]
    ok = len(found) == len(keys)
    missing = [k for k in keys if k not in found]
    return ok, f"expected {keys}; {'all found' if ok else f'missing {missing}'}"


def pct(xs: list[float | None], p: float) -> float | None:
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = max(0, min(len(xs) - 1, round(p / 100 * len(xs) + 0.5) - 1))   # nearest-rank
    return xs[k]


def summary(rows: list[dict]) -> dict:
    s = lambda k: [r[k] / 1000 for r in rows if r.get(k) is not None]
    mean = lambda xs: statistics.mean(xs) if xs else None
    correct = [r["correct"] for r in rows if r.get("correct") is not None]
    nums = [r["number_match"] for r in rows if r.get("number_match") is not None]
    judge = [r["judge_correct"] for r in rows if r.get("judge_correct") is not None]
    agent_rows = [r for r in rows if r.get("genie_agent_expected")]
    return {k: v for k, v in {
        "questions_scored": len(rows),
        "accuracy": mean([1.0 if c else 0.0 for c in correct]),
        "number_accuracy": mean([1.0 if c else 0.0 for c in nums]),
        "judge_accuracy": mean([1.0 if c else 0.0 for c in judge]),
        "genie_total_s_p50": pct(s("genie_total_ms"), 50),
        "genie_total_s_p95": pct(s("genie_total_ms"), 95),
        "search_plan_s_mean": mean(s("search_plan_ms")),
        "querying_s_mean": mean(s("querying_ms")),
        "writing_s_mean": mean(s("writing_ms")),
        "e2e_s_p50": pct(s("e2e_ms"), 50),
        "e2e_s_p95": pct(s("e2e_ms"), 95),
        "app_before_genie_s_mean": mean(s("app_before_genie_ms")),
        "memory_used_rate": mean([1.0 if r.get("used_memory") else 0.0 for r in rows if r.get("used_memory") is not None]),
        "sql_count_mean": mean([r["trace_sql_count"] for r in rows if r.get("trace_sql_count") is not None]),
        "agent_routed_when_expected": mean([1.0 if (r.get("trace_agent_calls") or 0) > 0 else 0.0 for r in agent_rows]),
    }.items() if v is not None}
