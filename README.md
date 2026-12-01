# Genie One eval

Measures how accurately and how fast Genie One answers real questions asked through the ChatGPT/Codex app, and how that changes as you curate (certification, metric views, Pages, instructions).

> **Status: in progress.** Ready: `config.yml`, the question template, the **collector** and **trace enrichment** (both tested against the ChatGPT/Codex app, `direct` connection). Still to come: matching to the question sheet, scoring + MLflow, the re-run tool and the Databricks Asset Bundle. `geval.py`, `sql/` and `viewask/` are dry-run code kept for that refactor.

## Running the collector (on a tester's laptop)

Needs [uv](https://docs.astral.sh/uv/) and a Databricks CLI login for the workspace (`databricks auth login --profile <name>`), named in `config.yml` under `auth.databricks_profile`.

```bash
uv run collector/collect.py                      # last 7 days: timings + Genie steps, upload to collector.upload_to
uv run collector/collect.py --since 2026-12-01   # only logs changed since a date
uv run collector/collect.py --no-upload          # local file only (~/.genie_one_eval/collector/)
```

One row per Genie call: `sent_at`, `genie_called_at`, `turn_ended_at`, `app_before_genie_ms`, `final_answer_after_call_ms`, `e2e_ms`, `response_id`, `conversation_id`, `genie_link`, and from Genie's step list `used_memory`, `sql_count`, `agent_calls`, `step_names`. No chat content is written: questions, answers and SQL come from the Genie trace table, joined on `response_id`. Run it as the tester who asked (Genie only returns your own conversations), ideally at the end of each day.

## Enriching with Genie's traces

Joins the collector's rows with the Genie One trace table (`traces.table`) on `response_id`: who asked, the question and answer, what Genie cited, Genie's own time split (`search_plan_ms`, `querying_ms`, `writing_ms`), SQL count and Genie agent calls (with the agents' space IDs, to check against `genie_agent_expected`). Works for `view_ask` and `genie_ask` answers alike.

```bash
uv run jobs/enrich.py                                  # collector files from the UC volume
uv run jobs/enrich.py --local ~/.genie_one_eval/collector
uv run jobs/enrich.py --all-traces --days 7            # every Genie answer in the window, with or without collector rows
```

Needs read access to the trace table and a SQL warehouse (`workspace.sql_warehouse_id`). Traces can take a few minutes to land.

## How it works

```
 testers ask in the app ──► Genie One trace table ──┐
        │                                            ├──► match ──► score ──► MLflow run + results table
        └─ question sheet (question, expected answer, Genie link)
 (optional) collector on a laptop ──► app-side timings ┘
 re-run tool ──► replays the sheet after each curation change (controlled, memory-aware)
```

1. **Question sheet.** Testers note questions they already know the answer to (`templates/question_sheet.csv`).
2. **Live usage.** Testers ask in the ChatGPT/Codex app as normal. Genie One traces record each answer.
3. **Collector (optional, one or two laptops).** Reads the app's local session logs and uploads timings and Genie IDs only, never chat content. This adds the app-side time (the model deciding to call Genie) to get end-to-end time.
4. **Match.** Links each sheet row to its Genie answer: exactly via the Genie link where testers pasted it, otherwise by tester + question text + time.
5. **Score.** Numbers within a tolerance; an MLflow judge for fact-based answers. Reports accuracy, Genie time (p50 / p95, split into search & plan / querying / writing), end-to-end time where the collector ran, what Genie cited, and whether it called a Genie agent.
6. **Re-run after each curation change.** Replays the sheet through `view_ask` (the same calls the app makes) as a dedicated test user, one MLflow run per round, so before/after is like for like.

## Question sheet

| Column | What to enter |
|---|---|
| `question` | The question, worded the way you'd naturally ask it |
| `expected_answer` | The answer you know is right: a number, a short list, or the key facts |
| `genie_link` | The "View the result in Databricks Genie" link from the answer panel. It gives an exact match to Genie's trace |
| `genie_agent_expected` | `Y` if a Genie agent exists for this question and you'd expect Genie to use it, `N` if not |

Delete the `(example)` row before use.

## Memory

Genie One remembers each user's past conversations, which can make repeat questions faster and score better.
- **Live usage:** each tester's *first* ask of a question is the clean result.
- **How it's detected:** memory use isn't in the Genie trace table. It shows up as an `episode_fetch` step in Genie's step list, which `view_poll_response` returns for a response, even after it has finished. Genie only returns a user's own conversations, so this has to run as the user who asked.
- **Live usage:** the collector (running as the tester) fetches the step list for each Genie response ID in the app's log and records `used_memory`, alongside Genie's step timings.
- **Re-runs:** the re-run tool records `used_memory` per answer. Each round can run **warm** (test user with history) and **cold** (reworded questions or a fresh test user). Comparing them shows whether memory changed the answer and how much faster it made it.

## Repo layout (planned)

```
config.yml                  # the only file to edit
templates/question_sheet.csv
collector/                  # laptop script (uv): app session logs → timings + IDs → UC volume
genie_one_eval/             # library: traces, matching, scoring, re-run (view_ask)
jobs/                       # Databricks jobs: enrich + score, re-run round
dashboards/                 # results dashboard
databricks.yml              # Databricks Asset Bundle: deploys jobs, volume paths, dashboard
```

## Requirements

- Genie One traces turned on, and read access to the trace table (`traces.table` in config).
- The plugin connected to the workspace in `workspace.host`.
- A UC volume testers can write to (`questions.sheet`, `collector.upload_to`).
- A serving endpoint for the judge (`scoring.judge_endpoint`).
