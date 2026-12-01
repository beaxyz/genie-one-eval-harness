# Genie One eval

Measures how accurately and how fast Genie One answers real questions asked through the ChatGPT/Codex app, and how that changes as you curate (certification, metric views, Pages, instructions).

> **Status: ready for trials.** The collector, trace enrichment, re-run tool and scoring + MLflow have been tested end to end on macOS with the ChatGPT/Codex app. Results live in MLflow (per-question scores, timings and traces), so no separate dashboard or deployment is needed. Windows is untested.

## Before you start (prerequisites)

Your Databricks admin and the organiser need these in place before testers start. All the values go into `config.yml`.

| # | What | Who | Goes in `config.yml` |
|---|---|---|---|
| 1 | **Genie One** turned on for the workspace testers will use (prod recommended, so answers come from real, curated data) | Admin | `workspace.host`, `workspace.workspace_id` |
| 2 | **The ChatGPT/Codex app in work mode, with the Genie plugin** connected to that workspace's Genie One MCP endpoint (`https://<workspace-host>/ai-gateway/mcp-services/system.ai.genie_one_mcp`). Testers must use **work mode**: only work-mode chats are logged on the laptop | Admin / IT | `genie.mcp_url` |
| 3 | **Genie One tracing turned on**, so every Genie answer lands in a Unity Catalog trace table, and the organiser can `SELECT` from it. Traces can take a few minutes to appear | Admin | `traces.table` |
| 4 | **A SQL warehouse** the organiser can use (`CAN USE`), to read the trace table | Admin | `workspace.sql_warehouse_id` |
| 5 | **A UC volume folder for the collector's files.** Testers need `USE CATALOG`, `USE SCHEMA` and `WRITE VOLUME` on it; the organiser needs `READ VOLUME` | Admin | `collector.upload_to` |
| 6 | **An MLflow experiment path** the organiser can write to (for example `/Shared/genie-one-eval`); share it with whoever should see the results | Organiser | `results.mlflow_experiment` |
| 7 | **A model for the LLM judge**: a serving endpoint the organiser can query, or leave it blank to use Databricks' built-in judge (needs partner-powered AI features turned on) | Admin | `scoring.judge_endpoint` |
| 8 | **A Databricks CLI profile** for every tester and the organiser, signed in as themselves with OAuth (`databricks auth login`), not a shared or service-principal login: Genie only returns each person's own conversations, which the memory check needs | Everyone | `auth.databricks_profile` |
| 9 | **Laptops can install and run `uv` and the Databricks CLI** (may need IT for admin rights), and reach PyPI (or your internal package mirror, via `UV_INDEX_URL`) and the workspace | IT | — |
| 10 | *(re-run rounds only)* a **test user** for before / after curation rounds, ideally with no Genie history so results aren't helped by memory | Admin | — |

> **Customer-managed keys (CMK):** if your account uses CMK for managed services, check with your Databricks account team that Genie One tracing (3) writes to your trace table before you start. Everything else here works the same with CMK.

## Who does what

| | Tester | Organiser |
|---|---|---|
| **Once** | Install two tools, log in to Databricks, get this folder | Fill in `config.yml`, share this folder with testers |
| **While testing** | Ask questions in the ChatGPT/Codex app as normal; note each one in the question sheet | — |
| **End of each day** | Run one command (the collector) | — |
| **After testing** | — | Collect the question sheets, run enrichment and scoring |

Nothing has to keep running while you test. The ChatGPT/Codex app already keeps a log of every chat on your computer; the collector reads that log afterwards, in a few seconds, and uploads only timings and IDs.

---

## For testers

### 1. One-time setup (about 10 minutes)

**Easiest: let Codex do it.** Open this folder in the Codex app and type:

> Set up this repo for me and check the collector runs (see AGENTS.md).

Codex will follow the steps below and tell you if anything needs you (such as signing in to Databricks in your browser). If you'd rather do it yourself:

1. **Install `uv`** (runs the scripts and fetches what they need):
   - macOS: open Terminal and run `curl -LsSf https://astral.sh/uv/install.sh | sh`
   - Windows: open PowerShell and run `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
2. **Install the Databricks CLI:**
   - macOS: `brew install databricks/tap/databricks` (or `curl -fsSL https://raw.githubusercontent.com/databricks/setup-cli/main/install.sh | sh`)
   - Windows: `winget install Databricks.DatabricksCLI`
3. **Sign in to Databricks** with the profile name your organiser gave you (it's `auth.databricks_profile` in `config.yml`):
   `databricks auth login --host <workspace URL> --profile <profile name>`
   A browser window opens; sign in as yourself.
4. **Check it works:** from this folder, run
   `uv run collector/collect.py --no-upload`
   It should print how many Genie calls it found (0 is fine before you've asked anything).

> **Windows:** the scripts are written to work on Windows, but this hasn't been tested yet. If step 4 fails, send the message it prints to your organiser.

### 2. While testing

1. Use the ChatGPT/Codex app as you normally would, in **work mode**, with the Genie plugin.
2. Ask questions you **already know the answer to**, worded the way you'd naturally ask them.
3. For each question, add a row to the question sheet (`templates/question_sheet.csv`, or the shared sheet your organiser gives you):

| Column | What to enter |
|---|---|
| `question` | The question exactly as you asked it |
| `expected_answer` | The answer you know is right: a number, a short list, or the key facts |
| `genie_link` | The **"View the result in Databricks Genie"** link under Genie's answer (right-click, copy link). It ties your row to Genie's answer exactly |
| `genie_agent_expected` | `Y` if there's a Genie agent for this topic and you'd expect Genie to use it, `N` if not |

Mix it up: simple lookups ("How many … last month?"), defined KPIs ("What's our SLA breach rate?"), and harder "why" or "what changed" questions.

> **Genie remembers your past conversations.** Don't re-ask the same question to check an answer: it may score better because Genie remembers its earlier answer. Reword it, or ask a colleague to try.

### 3. End of each day

From this folder, run:

```bash
uv run collector/collect.py
```

(or ask Codex: "run the collector"). It reads the last 7 days of your app logs, so missing a day is fine. It prints what it found and where it uploaded the file. That's it.

---

## What you get

For each Genie answer, one row combining the app's log, Genie's step list and Genie's trace:

| From | Fields |
|---|---|
| The app's log (collector) | when you sent the message, when the app called Genie, when the app's turn ended; `app_before_genie_ms`, `e2e_ms` (message sent → Genie's final answer) |
| Genie's step list (collector) | `used_memory`, `sql_count`, `agent_calls`, the step names and timings |
| Genie's trace (enrichment) | who asked, the question and Genie's answer, what Genie cited, Genie's time split: `search_plan_ms`, `querying_ms`, `writing_ms` |
| The question sheet (scoring) | the expected answer, so each Genie answer can be scored right / wrong |

Example (one question, ChatGPT app, `view_ask`):

| App before Genie | Genie: search & plan | querying | writing | Genie total | End to end | Memory | SQL |
|---|---|---|---|---|---|---|---|
| 6.7s | 23.5s | 8.0s | 4.0s | 35.4s | 42.7s | no | 1 |

The collector never writes your questions, Genie's answers or any SQL to its file: those are read later from Genie's own trace table, by the organiser.

---

## For the organiser

### Setting up

1. Check the [prerequisites](#before-you-start-prerequisites) are in place.
2. Fill in every `<...>` value in **`config.yml`** (see the table above for which prerequisite each comes from). Scripts stop with the field's name if a placeholder is left.
3. Give testers this folder (a zip or the repo link), with the filled-in `config.yml`, and the question sheet (`templates/question_sheet.csv`, or a shared copy).

### Collector options

```bash
uv run collector/collect.py                      # last 7 days: timings + Genie steps, upload to collector.upload_to
uv run collector/collect.py --since 2026-12-01   # only logs changed since a date
uv run collector/collect.py --no-upload          # local file only (~/.genie_one_eval/collector/)
```

Run it as the tester who asked: Genie only returns your own conversations, which the step list (and memory check) needs.

### Enriching with Genie's traces

Joins the collector's rows with the Genie One trace table (`traces.table`) on `response_id`: who asked, the question and answer, what Genie cited, Genie's own time split, SQL count and Genie agent calls (with the agents' space IDs, to check against `genie_agent_expected`). Works for `view_ask` and `genie_ask` answers alike.

```bash
uv run jobs/enrich.py                                  # collector files from the UC volume
uv run jobs/enrich.py --local ~/.genie_one_eval/collector
uv run jobs/enrich.py --all-traces --days 7            # every Genie answer in the window, with or without collector rows
```

Needs read access to the trace table and a SQL warehouse (`workspace.sql_warehouse_id`). Traces can take a few minutes to land.

### Scoring and MLflow

`jobs/score.py` matches each sheet row to a Genie answer (re-run index, else the row's Genie link, else the closest question text), joins Genie's trace, and scores it:
- **number check:** the expected answer's headline numbers (before any `(` or `;`, years left out) must all be in Genie's answer. Whole counts must match exactly; decimals and rates within `scoring.number_tolerance_pct`; a number written "about X" or "~X" also allows one unit in its last digit (about 7.4% accepts 7.3–7.5%)
- **LLM judge:** MLflow's Correctness judge against the expected answer, for every row (`scoring.judge_endpoint`, or MLflow's default judge if left blank)
- **correct** = the number check where the expected answer has headline numbers, else the judge

It logs one MLflow run per round to `results.mlflow_experiment`: a **trace per question with Genie's real timeline** (click a question in the evaluation view: app time, then Genie One → search & plan → each SQL query, with its query → writing answer), per-question assessments (correctness, number check, and each timing, SQL count and memory as its own column), a `scores.json` table, and metrics (`accuracy`, `number_accuracy`, `judge_accuracy`, `genie_total_s_p50/p95`, `search_plan_s_mean`, `querying_s_mean`, `writing_s_mean`, `e2e_s_p50/p95`, `memory_used_rate`, `sql_count_mean`, `agent_routed_when_expected`).

```bash
uv run jobs/score.py --round week1 --collector-volume                 # testers' app answers
uv run jobs/score.py --round baseline --rerun latest                   # a re-run round
```

### Re-run rounds (before / after curation)

`jobs/rerun.py` asks every sheet question through `view_ask` (the same calls the app's panel makes) as the signed-in user, so each curation round (baseline, +certification, +metric-views, +pages) is asked the same way. Genie memory applies: reword the sheet or use a fresh test user between rounds if you want cold results.

```bash
uv run jobs/rerun.py --round baseline
uv run jobs/score.py --round baseline --rerun latest
```

### A first trial run

Before testers start, try it end to end with about ten questions whose answers you know: a few simple lookups, a couple of defined KPIs, and two or three complex ones ("what changed and why", a comparison). Put them in a copy of `templates/question_sheet.csv`, for example `my_questions.csv`.

- **Re-run path (no app):** `uv run jobs/rerun.py --sheet my_questions.csv --round trial`, then `uv run jobs/score.py --sheet my_questions.csv --round trial --rerun latest`
- **Tester path (app):** ask the same questions in the ChatGPT/Codex app (work mode), each in a new chat, one at a time, and paste each Genie link into the sheet. Then `uv run collector/collect.py` and `uv run jobs/score.py --sheet my_questions.csv --round trial-app --collector-volume`

Open the MLflow experiment: each round is a run, with one row per question (its scores, timings and Genie's timeline).

---

## How it works

```
 1. ASK            Genie One answers each question
                   (a tester in the ChatGPT/Codex app, or jobs/rerun.py for a curation round)
                         │  response_id
                         ▼
 2. COLLECT        app session log (collector)  ──► sent / called times, memory, Genie's steps
                   Genie One trace table        ──► question, answer, Genie's spans + times
                         │
                         ▼
 3. MATCH          each question-sheet row ↔ its Genie answer (re-run row, Genie link, or question text)
                         │
                         ▼
 4. BUILD TRACES   jobs/score.py logs one MLflow trace per question, from Genie's real spans:
                   question ─┬─ app: model decides, calls Genie        (app answers only)
                             └─ Genie One ─┬─ search & plan
                                           ├─ SQL query × n  (each with its query)
                                           └─ writing answer
                         │
                         ▼
 5. EVALUATE       mlflow.genai.evaluate(those traces + the sheet's expected answers)
                   scorers: correctness (LLM judge) · number_match · and one per metric, read
                   from the trace: genie_total_s · search_plan_s · querying_s · writing_s ·
                   e2e_s · app_before_genie_s · sql_count · used_memory
                         │
                         ▼
 6. SAVE + CHECK   MLflow attaches each score to its question's trace; score.py then checks every
                   trace has all its values and re-saves any that didn't land. Run-level metrics
                   (accuracy, p50 / p95) and a scores.json table are logged on the run.
                         │
                         ▼
 7. VIEW           MLflow evaluation run: one row per question (its trace + its scores);
                   click a row for Genie's timeline
```

Note: MLflow's `evaluate` works on its own copy of each trace (it copies traces handed to it into the evaluation run), which is why step 6 checks the saved scores rather than assuming they all landed.

1. **Question sheet.** Testers note questions they already know the answer to.
2. **Live usage.** Testers ask in the ChatGPT/Codex app as normal. Genie One traces record each answer.
3. **Collector.** Reads the app's local session logs and Genie's step list; uploads timings, IDs and step names only, never chat content.
4. **Match.** Links each sheet row to its Genie answer: exactly via the Genie link where testers pasted it, otherwise by tester + question text + time.
5. **Score.** Numbers within a tolerance; an MLflow judge for fact-based answers. Reports accuracy, Genie time (p50 / p95, split into search & plan / querying / writing), end-to-end time, what Genie cited, whether it used memory and whether it called a Genie agent.
6. **Re-run after each curation change.** Replays the sheet through `view_ask` (the same calls the app makes) as a dedicated test user, one MLflow run per round, so before/after is like for like.

## Memory

Genie One remembers each user's past conversations, which can make repeat questions faster and score better.
- **How it's detected:** memory use isn't in the Genie trace table. It shows up as an `episode_fetch` step in Genie's step list, which `view_poll_response` returns for a response, even after it has finished. Genie only returns a user's own conversations, so this runs as the user who asked.
- **Live usage:** the collector records `used_memory` per answer; each tester's *first* ask of a question is the clean result.
- **Re-runs:** each round can run **warm** (test user with history) and **cold** (reworded questions or a fresh test user). Comparing them shows whether memory changed the answer and how much faster it made it.

## Repo layout

```
config.yml                  # the only file to edit
templates/                  # question sheet (blank, with one example row)
collector/collect.py        # laptop script: app session logs + Genie steps → timings, IDs → UC volume
genie_one_eval/             # shared code: config, app-log parser, Genie One MCP client, traces
jobs/enrich.py              # joins collector rows with Genie's traces (for inspection)
jobs/rerun.py               # asks the sheet through view_ask, for curation rounds
jobs/score.py               # match + score + MLflow run per round
AGENTS.md                   # instructions Codex follows when a tester asks it to set up / run things
```
