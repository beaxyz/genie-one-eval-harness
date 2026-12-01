# Instructions for Codex (and other coding agents) in this repo

The person asking is usually a business tester, not a developer. Keep replies short and plain, do the steps for them, and only ask them to act when you must (signing in in a browser, installing with admin rights).

## "Set this up" / "check the collector runs"

1. Check `uv` is installed: `uv --version`. If not, install it:
   - macOS / Linux: `curl -LsSf https://astral.sh/uv/install.sh | sh`
   - Windows (PowerShell): `powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"`
2. Check the Databricks CLI is installed: `databricks --version`. If not:
   - macOS: `brew install databricks/tap/databricks`
   - Windows: `winget install Databricks.DatabricksCLI`
3. Read `config.yml`. Note `workspace.host` and `auth.databricks_profile`. If either is still a `<placeholder>`, stop and tell the person to ask their organiser for the filled-in `config.yml`.
4. Check the sign-in: `databricks auth token --profile <auth.databricks_profile>`. Treat the output as a secret: never print, quote or save it; only check whether the command succeeded. If it fails, run `databricks auth login --host <workspace.host> --profile <auth.databricks_profile>` and tell the person a browser window will open for them to sign in.
5. Run `uv run collector/collect.py --no-upload` and report the line it prints ("… Genie calls"). 0 calls is fine before they've asked Genie anything.

## "Run the collector"

Run `uv run collector/collect.py` from the repo root and report what it printed: how many Genie calls it found and where it uploaded. If it says a config value is a placeholder, or the upload fails with a permissions error, tell the person to send that message to their organiser.

## Rules

- Never print, log or paste tokens, `~/.databrickscfg`, or the raw output of Genie MCP tools (it can contain access tokens).
- Don't edit `config.yml` unless the person asks; it comes from their organiser.
- Don't read or summarise the person's chat logs in `~/.codex/sessions`; the collector extracts only timings and IDs.
