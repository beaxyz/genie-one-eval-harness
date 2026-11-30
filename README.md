# Genie vs Codex evals (Arm dry run on fevm-app-demo)

Domain: `app_demo_catalog.people_demo` · workspace fevm-app-demo (7474647395798045) · CLI profile `app-demo`

| File | What |
|---|---|
| `questions.json` | 5 questions + ground truth, checks, traps |
| `ground_truth.sql` | SQL behind the q5 (EMEA Customer Support) truth |
| `codex_homes/genie/` | Codex config for A and C: Genie One MCP only |
| `codex_homes/arm_plugin/` | Codex config for B: `people-analytics` skill + DBSQL MCP |
| `results/` | outputs |

Each `codex_homes/<x>` is a whole CODEX_HOME, so nothing from `~/.codex` (your MCPs, plugins, hooks,
AGENTS.md, memories) leaks into a run. Session logs land in `codex_homes/<x>/sessions/`.

Run (uv installs mlflow + databricks-sdk on first use):

    cd ~/vscode/genie_codex_evals
    uv run geval.py run    --scenario A --tag dry1     # ask all questions via codex exec (--only q1,q3 / --repeats 3)
    uv run geval.py run    --scenario B --tag dry1
    uv run geval.py enrich --tag dry1                  # Genie trace + query history timings (wait ~10 min after runs)
    uv run geval.py log    --tag dry1                  # score + log to MLflow /Shared/arm-genie-codex-eval

C (next day, after curation): `uv run geval.py run --scenario C --tag dry1`, then enrich + log again.
Raw files per question: results/<tag>/<scenario>/<qid>_r<n>.{events.jsonl,answer.md}; summary rows in runs.jsonl.
