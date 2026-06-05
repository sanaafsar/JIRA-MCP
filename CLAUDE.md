# CLAUDE.md

Guidance for Claude Code when working in this repository.

## Session Continuity
If `SESSION.md` exists in the project root, read it at session start and after any
compaction. It contains the current task, progress, and the exact next step to
resume from.

## What this is
A small, self-contained [MCP](https://modelcontextprotocol.io) server (single
file: `server.py`) that talks to an on-prem **Jira Server / Data Center**
instance over REST API v2 using HTTP basic auth. Built with
[FastMCP](https://github.com/jlowin/fastmcp). The MCP name is `jira-custom`
(chosen so it never collides with any stock `jira` MCP).

## Layout
- `server.py` — the whole server: HTTP helpers, tools, and the `main()` entry point.
- `.env` — real credentials + team roster (**git-ignored**, never commit).
- `.env.example` — committed template; placeholders only.
- `requirements.txt` — pinned runtime deps (`fastmcp`, `httpx`, `python-dotenv`).
- `.venv/` — local virtualenv (git-ignored).

## Configuration
All settings come from environment variables, loaded from a `.env` sitting next
to `server.py` (resolved by script path, not cwd, so it works from any directory):
`JIRA_URL`, `JIRA_USERNAME`, `JIRA_PASSWORD`, `JIRA_SSL_VERIFY`, `JIRA_TEAM`.
Each can be overridden by the matching CLI flag (`--jira-url`, etc.).
`JIRA_TEAM` is a comma-separated list of usernames powering `jira_team_issues`.

## Run / test
```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe server.py        # serves over stdio
```
There is no automated test suite. To smoke-test, import `server` and call a tool,
or use the `jira_whoami` tool as a live connectivity/credential check.

## Conventions & gotchas
- **`maxResults` quirk:** this Jira instance mangles any explicit `maxResults` on
  `/search` to `0` (zero issues). Never send it — page with `startAt` (server page
  size 50) and trim client-side. See `_search()`.
- New tools: decorate with `@mcp.tool`, accept simple typed args, and return a
  JSON-serializable dict. Keep responses compact (see `_compact_issue`); reach
  Jira only through `_request()` so error messages stay consistent.
- **Never hardcode secrets or the internal Jira hostname** in tracked files,
  docstrings, or examples — use `.env` and generic placeholders (`<your-jira-host>`,
  `jdoe`, etc.). `.env` is the only place real values belong.
