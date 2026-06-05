# Custom Jira MCP server

A small, self-contained [MCP](https://modelcontextprotocol.io) server that talks
directly to the on-prem Jira Server / Data Center instance at
`https://<address>:<port>` over REST API v2 using HTTP basic auth.

Built with [FastMCP](https://github.com/jlowin/fastmcp). Single file: `server.py`.

## Tools

| Tool | What it does |
|------|--------------|
| `jira_whoami` | Profile of the authenticated user (handy connectivity/credential check) |
| `jira_search` | Search issues by JQL |
| `jira_my_issues` | Issues assigned to you (open by default) |
| `jira_team_members` | The configured team roster (from `JIRA_TEAM`) |
| `jira_team_issues` | Issues assigned to your team; pass `extra_jql` to narrow (e.g. `project = BTC AND updated >= -7d`) |
| `jira_get_issue` | Fetch one issue by key (compact, or `raw=true` for full payload) |
| `jira_create_issue` | Create an issue |
| `jira_update_issue` | Update fields on an issue |
| `jira_add_comment` | Comment on an issue |
| `jira_list_transitions` | Workflow transitions available on an issue |
| `jira_transition_issue` | Move an issue through a transition (by id or name) |
| `jira_list_projects` | All projects visible to you |

## Setup

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
copy .env.example .env   # then edit .env with your real values
```

`.env` (git-ignored) holds the credentials and team roster the server reads on
startup:

| Variable | Purpose |
|----------|---------|
| `JIRA_URL` | Base URL of the Jira instance |
| `JIRA_USERNAME` / `JIRA_PASSWORD` | HTTP basic-auth credentials |
| `JIRA_SSL_VERIFY` | `true`/`false` — set `false` only for self-signed certs |
| `JIRA_TEAM` | Comma-separated usernames of your team (powers `jira_team_issues`) |

## Running

The server loads `.env` automatically (from this directory, regardless of the
current working directory), so no flags are needed:

```powershell
.venv\Scripts\python.exe server.py
```

Every value can still be overridden with a flag if you prefer:
`--jira-url`, `--jira-username`, `--jira-password`, `--ssl-verify`, `--team`.

## Using it from Claude Code

Register the server once at **user scope** so it is available in every project on
your machine (it reads credentials from `.env`, so no secrets go in any Claude
config):

```bash
claude mcp add --scope user jira-custom -- "<repo>\.venv\Scripts\python.exe" "<repo>\server.py"
```

Replace `<repo>` with the absolute path to this checkout on your machine.

Then `claude mcp list` should show **`jira-custom`**, and `/mcp` reports its
status inside a session. It is deliberately named `jira-custom` so it does not
collide with any existing `jira` MCP.

> Keep this folder where it is — the registration uses absolute paths to
> `.venv` and `server.py`. If you move the repo, re-run `claude mcp add` with the
> new paths (and recreate `.venv`, since virtualenvs don't relocate).

## Implementation note: the `maxResults` quirk

This Jira instance mangles any explicit `maxResults` parameter on `/search` to
`0`, returning zero issues. The server therefore never sends `maxResults`; it
pages through results with `startAt` (server page size is 50) and trims to the
requested count client-side. See `_search()` in `server.py`.
