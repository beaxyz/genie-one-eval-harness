# Genie One eval

Measures how accurately and how fast Genie One answers real questions asked through the ChatGPT/Codex app, and how that changes as you curate (certification, metric views, Pages, instructions).

> **Status: ready for trials.** Tested end to end on macOS with the ChatGPT/Codex app. Results live in MLflow (per-question scores, timings and traces), so no separate dashboard or deployment is needed. Windows is untested.

## How it works

```
 1. ASK            Genie One answers each question
                    (in the ChatGPT/Codex app, or jobs/rerun.py for a curation round)
                          │  response_id
                          ▼
 2. COLLECT        app session log (collector)  ──► sent / called times, memory, Genie's steps   [organiser only]
                    Genie One trace table        ──► question, answer, Genie's spans + times      [everyone]
                          │
                          ▼
 3. MATCH          each question-sheet row ↔ its Genie answer (re-run row, Genie link, or question text)
                          │
                          ▼
 4. BUILD TRACES   jobs/score.py logs one MLflow trace per question, from Genie's real spans:
                    question ─┬─ codex → genie                            (app answers only)
                              └─ Genie One ─┬─ search & plan
                                            ├─ SQL query × n  (each with its query)
                                            └─ writing answer
                          │
                          ▼
 5. EVALUATE       mlflow.genai.evaluate(those traces + the sheet's expected answers)
                    scorers: correctness (LLM judge) · number_match · and one per metric, read
                    from the trace: genie_total_s · search_plan_s · querying_s · writing_s ·
                    e2e_s · codex_to_genie_s · sql_count · used_memory
                          │
                          ▼
 6. SAVE + CHECK   MLflow attaches each score to its question's trace; score.py checks every
                    trace has all its values and re-saves any that didn't land. Run-level metrics
                    (accuracy, p50 / p95) and scores.json are logged on the run.
                          │
                          ▼
 7. VIEW           MLflow evaluation run: one row per question (its trace + its scores);
                    click a row for Genie's timeline
```

*Note: MLflow's `evaluate` works on its own copy of each trace, which is why step 6 verifies saved scores rather than assuming they all landed.*

### Memory

Genie One remembers each user's past conversations, which can make repeat questions faster and score better.
- **Detection (organiser only):** memory use isn't in the trace table — it appears as an `episode_fetch` step in Genie's step list (`view_poll_response`), which Genie only returns to the user who asked.
- **Live testing:** each person's *first* ask of a question is the clean result. Don't re-ask the same question to check an answer — reword it or ask a colleague.
- **Re-runs:** run **warm** (user with history) vs **cold** (reworded questions or a fresh test user) to measure memory's effect.

---

## Who does what

One person — the **organiser** — sets up this repo, runs through a ground-truth question sheet in the ChatGPT/Codex desktop app, and runs the collector to capture end-to-end app timings and memory use.

**Other testers** install nothing: they ask questions in any ChatGPT interface (desktop or browser) and paste their Genie links (and ground-truth answers, where known) into the shared question sheet. Their answers are pulled straight from the Genie One trace table (`score.py --all-traces`).

| | Organiser | Other testers |
|---|---|---|
| **Setup** | Fill in `config.yml`, install `uv` + Databricks CLI, sign in | None |
| **While testing** | Ask ground-truth questions in ChatGPT/Codex desktop app (**work mode**); log them in the sheet | Ask questions in any ChatGPT interface; log them + Genie links in the shared sheet (ground truths optional, helpful) |
| **End of day** | Run `uv run collector/collect.py` (reads local logs in seconds) | — |
| **After testing** | Run `jobs/score.py` to score accuracy and log timings + traces to MLflow | — |

Nothing runs in the background while testing: the desktop app already writes local work-mode session logs (`~/.codex/sessions`), and the collector reads them afterwards.

> **Other Codex MCP setups (e.g. DBSQL MCP):** the desktop app logs timestamps for all work-mode tool calls in the same `~/.codex/sessions` files. The collector currently extracts Genie One calls (`view_ask` / `genie_ask`), and can be extended to other MCP tools if you also want Codex-side timings for a custom plugin path.

---

## What you get

For each Genie answer, one row combining the app's log, Genie's step list, Genie's trace and the question sheet:

| From | Fields | Organiser | Other testers |
|---|---|---|---|
| App log (collector) | `codex_to_genie_ms` (message sent → Genie called), `e2e_ms` (message sent → Genie's final answer) | ✅ | — |
| Genie step list (collector) | `used_memory`, `sql_count`, `agent_calls`, step names and timings | ✅ | — |
| Genie trace table | who asked, question and answer, citations, Genie's time split (`search_plan_ms`, `querying_ms`, `writing_ms`), SQL count, agent calls | ✅ | ✅ |
| Question sheet (scoring) | expected answer → right / wrong (number check + LLM judge), per question and per round (accuracy, p50/p95) | ✅ | ✅ (where provided) |

### Timing breakdown

```
  Organiser (desktop app + collector)                    Other testers (any ChatGPT interface)
  ─────────────────────────────────────                  ───────────────────────────────────

  ┌─────────┬──────────────────────────────────────┐     ┌──────────────────────────────────┐
  │ Codex → │            Genie One                  │     │            Genie One              │
  │  Genie  │                                        │     │                                    │
  │         ├──────────┬───────────┬───────────────┤     ├──────────┬───────────┬───────────┤
  │         │ search & │  querying │   writing     │     │ search & │  querying │  writing  │
  │         │  plan    │  (SQL×n)  │   answer      │     │  plan    │  (SQL×n)  │  answer   │
  └─────────┴──────────┴───────────┴───────────────┘     └──────────┴───────────┴───────────┘
  ◄── codex_to_genie_ms ──►◄── genie_total_ms ──────►     ◄────── genie_total_ms ──────────►
  ◄──────────────── e2e_ms (message → answer) ──────►

  Measured: Codex overhead, Genie time split,          Measured: Genie time split,
  end-to-end, memory, SQL count, accuracy               SQL count, accuracy
```

Example (one question, ChatGPT app, `view_ask`):

| | Codex → Genie | Genie: search & plan | querying | writing | Genie total | End to end | Memory | SQL | Correct |
|---|---|---|---|---|---|---|---|---|---|
| Organiser | 6.7s | 23.5s | 8.0s | 4.0s | 35.4s | 42.7s | no | 1 | ✓ |
| Other tester | — | 23.5s | 8.0s | 4.0s | 35.4s | — | — | 1 | ✓ |

The collector never writes questions, answers or SQL to its file — only timings and IDs. Questions and answers are read later from Genie's own trace table.

---

## Before you start (prerequisites)

Prerequisites 1–7 are workspace/admin setup; 8–9 are for the organiser's laptop only; 10 is only for before/after curation re-runs. Other testers need nothing beyond access to the ChatGPT Genie plugin.

| # | What | Who | Goes in `config.yml` |
|---|---|---|---|
| 1 | **Genie One** turned on for the workspace testers will use (prod recommended, so answers come from real, curated data) | Admin | `workspace.host`, `workspace.workspace_id` |
| 2 | **ChatGPT/Codex app with the Genie plugin** connected to `https://<workspace-host>/ai-gateway/mcp-services/system.ai.genie_one_mcp`. The organiser must use the **desktop app in work mode** so local session logs are written; other testers can use desktop or browser (traces still land) | Admin / IT | `genie.mcp_url` |
| 3 | **Genie One tracing turned on (Beta)** so every answer lands in a UC trace table, and the organiser has `SELECT` on it ([setup docs](https://docs.databricks.com/aws/en/ai-gateway/genie-traces): requires Unity Gateway, Enhanced Unity Gateway Beta preview on the account, unified trace table configured by a metastore admin, and the Genie One Tracing workspace preview). Traces can take a few minutes to appear | Admin | `traces.table` |
| 4 | **A SQL warehouse** the organiser has `CAN USE` on, to read the trace table | Admin | `workspace.sql_warehouse_id` |
| 5 | **A UC volume folder** for the organiser's collector files (`USE CATALOG`, `USE SCHEMA`, `READ VOLUME`, `WRITE VOLUME`). Stores timing/ID files only, never chat content. Optional if running locally with `--collector-local` or `--all-traces` | Admin | `collector.upload_to` |
| 6 | **An MLflow experiment path** (e.g. `/Shared/genie-one-eval`). Standard Workspace Access entitlement (not Consumer-only) is sufficient to create and write to it; share with anyone reviewing results | Organiser | `results.mlflow_experiment` |
| 7 | **A model for the LLM judge:** a serving endpoint the organiser has `CAN QUERY` on (e.g. an external OpenAI endpoint), or leave blank for Databricks' built-in judge (needs partner-powered AI features enabled) | Admin | `scoring.judge_endpoint` |
| 8 | *(Organiser only)* **A Databricks CLI OAuth profile** (`databricks auth login`), signed in as yourself — not a shared or service-principal login. The ChatGPT plugin's OAuth stays inside the app, so these Python scripts need the CLI profile to query traces, write MLflow runs, and fetch your own Genie step list for the memory check | Organiser | `auth.databricks_profile` |
| 9 | *(Organiser only)* **Laptop can install `uv` and the Databricks CLI** (may need IT admin rights) and reach PyPI (or your internal mirror via `UV_INDEX_URL`) and the workspace | IT | — |
| 10 | *(Re-run rounds only)* **A test user** with no Genie history, for clean before/after curation comparisons with `jobs/rerun.py` | Admin | — |

> **Customer-managed keys (CMK):** if your account uses CMK for managed services, check with your Databricks account team that Genie One tracing (3) writes to your trace table before starting.

---

## Organiser guide (setup & running)

### 1. One-time setup (about 10 minutes)

1. **Get this repo** (clone or download it) and fill in every `<...>` value in **`config.yml`** (scripts stop and name any placeholder left blank).
2. **Share the question sheet** (`templates/question_sheet.csv`, or a shared spreadsheet copy) with other testers.
3. **Install tools and sign in.** Easiest: open this folder in the Codex app and type:

   > Set up this repo for me and check the collector runs (see AGENTS.md).

   Or run these steps yourself in a terminal inside this folder (there's no separate install step for the repo — `uv run` fetches each script's Python dependencies automatically on first run):

   - **Install `uv`:**
     - macOS: `curl -LsSf https://astral.sh/uv/install.sh | sh`
     - Windows (PowerShell): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
   - **Install the Databricks CLI:**
     - macOS: `brew install databricks/tap/databricks` (or `curl -fsSL https://raw.githubusercontent.com/databricks/setup-cli/main/install.sh | sh`)
     - Windows: `winget install Databricks.DatabricksCLI`
   - **Sign in** with the profile name from `config.yml` (`auth.databricks_profile`):
     ```bash
     databricks auth login --host <workspace URL> --profile <profile name>
     ```
   - **Check it works:**
     ```bash
     uv run collector/collect.py --no-upload
     ```
     First run downloads dependencies (a few seconds), then prints how many Genie calls it found (0 is fine before asking anything).

> **Windows:** scripts are written to work on Windows, but untested.

### 2. Ask questions & run the collector (end of each day)

Ask the ground-truth questions in the ChatGPT/Codex desktop app (**work mode**, with the Genie plugin), logging each row + Genie link in the question sheet. At the end of each day, run:

```bash
uv run collector/collect.py                      # last 7 days → uploads timings + IDs to collector.upload_to
uv run collector/collect.py --since 2026-12-01   # only logs changed since a date
uv run collector/collect.py --no-upload          # local file only (~/.genie_one_eval/collector/)
```

(Or ask Codex: *"run the collector"*.) Always run it as the person who asked, so Genie returns your step list for the memory check.

### 3. Score and log to MLflow

`jobs/score.py` matches each sheet row to a Genie answer (re-run index → Genie link → closest question text), joins Genie's trace, and scores it:
- **Number check:** headline numbers in `expected_answer` (before any `(` or `;`, years ignored) must appear in Genie's answer — exact for whole counts, within `scoring.number_tolerance_pct` for decimals/rates (plus ±1 in the last digit for `"about X"` / `"~X"`).
- **LLM judge:** MLflow's `Correctness` judge against `expected_answer` (`scoring.judge_endpoint`, or Databricks' built-in judge if blank).
- **Overall `correct`:** number check when `expected_answer` has headline numbers, otherwise the LLM judge.

It logs one MLflow run per round to `results.mlflow_experiment` with a per-question trace timeline, assessments, `scores.json`, and summary metrics (`accuracy`, `number_accuracy`, `judge_accuracy`, `genie_total_s_p50/p95`, `search_plan_s_mean`, `querying_s_mean`, `writing_s_mean`, `e2e_s_p50/p95`, `codex_to_genie_s_mean`, `memory_used_rate`, `sql_count_mean`, `agent_routed_when_expected`).

```bash
uv run jobs/score.py --round week1 --all-traces --collector-volume    # recommended: organiser's app timings + all testers' traces
uv run jobs/score.py --round week1 --all-traces                       # trace table only (no collector needed)
uv run jobs/score.py --round week1 --collector-volume                 # organiser's collector rows only
uv run jobs/score.py --round baseline --rerun latest                  # a re-run round
```

### 4. Inspect enriched traces (optional)

`jobs/enrich.py` joins collector rows with Genie's trace table to a local JSONL file (`~/.genie_one_eval/enriched/`) without scoring — useful for debugging or inspecting all answers in a window (including ad-hoc questions without ground truth):

```bash
uv run jobs/enrich.py --all-traces --days 7
uv run jobs/enrich.py --local ~/.genie_one_eval/collector
```

### 5. Re-run rounds (before / after curation)

Once you've made curation changes — adding certification, metric views, ontology snippets landing, Pages, instructions — `jobs/rerun.py` replays the same question sheet through `view_ask` (the same MCP calls the app panel makes) as a dedicated test user so each round is asked identically. No app is involved, so there's no Codex overhead — just Genie's own time and accuracy. One MLflow run per round makes before/after like for like.

```bash
uv run jobs/rerun.py --round +certification
uv run jobs/score.py --round +certification --rerun latest
```

### 6. Recommended first trial run

Before rolling out to testers, test end to end with ~10 questions whose answers you know (a few simple lookups, a couple of KPIs, 2–3 complex "why" questions) in a copy of `templates/question_sheet.csv` (e.g. `my_questions.csv`):

- **App + collector:** ask them in the ChatGPT/Codex desktop app (work mode, new chat per question), paste each Genie link into the sheet, then run `uv run collector/collect.py` and `uv run jobs/score.py --sheet my_questions.csv --round trial-app --all-traces --collector-volume`
- **Re-run (no app):** `uv run jobs/rerun.py --sheet my_questions.csv --round trial`, then `uv run jobs/score.py --sheet my_questions.csv --round trial --rerun latest`

Open the MLflow experiment to confirm each question appears with its scores, timings and span timeline.

---

## For other testers

No install, no CLI, no repo.

1. Ask questions in the ChatGPT app (desktop or browser) with the Genie plugin connected, worded the way you'd naturally ask them. Mix simple lookups, defined KPIs, and harder "why" / "what changed" questions.
2. Add a row to the shared question sheet for each question:

| Column | What to enter |
|---|---|
| `question` | The question as you asked it |
| `expected_answer` | The answer you know is right (a number, short list, or key facts). Leave blank if unsure — Genie's latency, SQL count and citations are still captured from traces |
| `genie_link` | The **"View the result in Databricks Genie"** link under Genie's answer (right-click → copy link) |
| `genie_agent_expected` | `Y` if you'd expect Genie to route to a specific Genie agent, `N` if not |

> **Don't re-ask the same question to double-check an answer:** Genie remembers your past conversations and may score faster or better on repeat asks. Reword it, or ask a colleague to try.

---

## Repo layout

```
config.yml                  # the only file to edit
templates/                  # blank question sheet (with one example row)
collector/collect.py        # organiser laptop script: app logs + Genie steps → timings & IDs → UC volume
genie_one_eval/             # shared library: config, app-log parser, Genie MCP client, traces, scoring helpers
jobs/enrich.py              # joins collector rows with Genie traces (local JSONL inspection)
jobs/rerun.py               # replays the question sheet via view_ask for before/after curation rounds
jobs/score.py               # matches sheet ↔ answers, scores (numbers + LLM judge), logs MLflow run
AGENTS.md                   # instructions Codex follows when asked to set up or run the collector
```
