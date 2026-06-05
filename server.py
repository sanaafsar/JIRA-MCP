"""Custom Jira MCP server.

A small, self-contained Model Context Protocol server that talks directly to an
on-prem Jira Server / Data Center instance over the REST API v2 using HTTP basic
auth. Built with FastMCP.

Credentials and the team roster are read from a ``.env`` file sitting next to
this script (see ``.env.example``); it is git-ignored so secrets never get
committed. With ``.env`` in place, just run:

    python server.py

The same settings can be supplied via environment variables
(JIRA_URL, JIRA_USERNAME, JIRA_PASSWORD, JIRA_SSL_VERIFY, JIRA_TEAM) or
overridden with the matching CLI flags
(--jira-url, --jira-username, --jira-password, --ssl-verify, --team).
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

import httpx
from dotenv import load_dotenv
from fastmcp import FastMCP

# Load .env from this script's directory (not the cwd), so credentials are found
# no matter which project directory the server is launched from.
load_dotenv(Path(__file__).with_name(".env"))

mcp = FastMCP("jira-custom")

# Comma-separated usernames of your team, from JIRA_TEAM. Populated in main().
_team: list[str] = []

# Populated in main() once we have credentials. Tools reach through this module
# global so they don't each have to rebuild a client.
_client: httpx.Client | None = None


def client() -> httpx.Client:
    if _client is None:
        raise RuntimeError("Jira client not initialised; start the server via main().")
    return _client


# --------------------------------------------------------------------------- #
# Low-level request helpers
# --------------------------------------------------------------------------- #
def _request(method: str, path: str, **kwargs: Any) -> Any:
    """Send a request to /rest/api/2/<path> and return parsed JSON (or None)."""
    resp = client().request(method, f"/rest/api/2/{path.lstrip('/')}", **kwargs)
    if resp.status_code >= 400:
        # Jira returns useful messages in errorMessages / errors; surface them.
        detail = resp.text
        try:
            data = resp.json()
            msgs = data.get("errorMessages", []) + [
                f"{k}: {v}" for k, v in data.get("errors", {}).items()
            ]
            if msgs:
                detail = "; ".join(msgs)
        except Exception:
            pass
        raise RuntimeError(f"Jira {method} {path} -> {resp.status_code}: {detail}")
    if not resp.content or resp.status_code == 204:
        return None
    return resp.json()


def _compact_issue(issue: dict[str, Any]) -> dict[str, Any]:
    """Trim a raw Jira issue down to the fields that matter to a reader."""
    f = issue.get("fields", {}) or {}

    def name(obj: Any) -> Any:
        if isinstance(obj, dict):
            return obj.get("displayName") or obj.get("name") or obj.get("value")
        return obj

    return {
        "key": issue.get("key"),
        "summary": f.get("summary"),
        "status": name(f.get("status")),
        "type": name(f.get("issuetype")),
        "priority": name(f.get("priority")),
        "assignee": name(f.get("assignee")),
        "reporter": name(f.get("reporter")),
        "created": f.get("created"),
        "updated": f.get("updated"),
        "labels": f.get("labels"),
        "url": f"{str(client().base_url).rstrip('/')}/browse/{issue.get('key')}",
    }


# --------------------------------------------------------------------------- #
# Tools
# --------------------------------------------------------------------------- #
@mcp.tool
def jira_whoami() -> dict[str, Any]:
    """Return the profile of the currently authenticated Jira user.

    Useful as a connectivity / credential check.
    """
    me = _request("GET", "myself")
    return {
        "name": me.get("name"),
        "displayName": me.get("displayName"),
        "emailAddress": me.get("emailAddress"),
        "active": me.get("active"),
        "timeZone": me.get("timeZone"),
    }


def _search(jql: str, max_results: int = 25, fields: str | None = None) -> dict[str, Any]:
    """Core JQL search, callable from other tools (the @mcp.tool wrapper is not).

    NOTE: This Jira instance mangles any explicit ``maxResults`` parameter to 0
    (returning zero issues). We therefore never send it and instead page through
    results with ``startAt`` using the server's fixed page size, trimming to the
    requested count client-side.
    """
    field_list = (
        fields.split(",")
        if fields
        else ["summary", "status", "issuetype", "priority", "assignee",
              "reporter", "created", "updated", "labels"]
    )
    want = max(1, min(max_results, 200))
    collected: list[dict[str, Any]] = []
    start = 0
    total = 0
    while len(collected) < want:
        data = _request(
            "POST", "search", json={"jql": jql, "startAt": start, "fields": field_list}
        )
        total = data.get("total", 0)
        page = data.get("issues", [])
        if not page:
            break
        collected.extend(page)
        start += len(page)
        if start >= total:
            break

    collected = collected[:want]
    return {
        "total": total,
        "count": len(collected),
        "issues": [_compact_issue(i) for i in collected],
    }


@mcp.tool
def jira_search(jql: str, max_results: int = 25, fields: str | None = None) -> dict[str, Any]:
    """Search issues with a JQL query.

    Args:
        jql: A Jira Query Language string, e.g. "project = ABC AND status = Open ORDER BY updated DESC".
        max_results: Maximum number of issues to return (1-100).
        fields: Optional comma-separated list of fields to fetch. Defaults to a
            compact common set. Pass "*all" for everything.
    """
    return _search(jql, max_results=max_results, fields=fields)


@mcp.tool
def jira_my_issues(max_results: int = 25, include_done: bool = False) -> dict[str, Any]:
    """List issues currently assigned to you, most recently updated first.

    Args:
        max_results: Maximum number of issues to return (1-100).
        include_done: If False (default), excludes issues in a Done/closed status category.
    """
    jql = "assignee = currentUser()"
    if not include_done:
        jql += " AND statusCategory != Done"
    jql += " ORDER BY updated DESC"
    return _search(jql, max_results=max_results)


@mcp.tool
def jira_team_members() -> dict[str, Any]:
    """Return the configured team roster (from the JIRA_TEAM env var).

    These are the Jira usernames used by jira_team_issues.
    """
    return {"count": len(_team), "members": list(_team)}


@mcp.tool
def jira_team_issues(extra_jql: str | None = None, max_results: int = 50) -> dict[str, Any]:
    """Search issues assigned to your configured team (JIRA_TEAM).

    Args:
        extra_jql: Optional JQL appended with AND to narrow the search, e.g.
            "project = BTC AND updated >= -7d" or "fixVersion = '3.7'".
        max_results: Maximum number of issues to return (1-200).

    Results are ordered by assignee, then most recently updated.
    """
    if not _team:
        raise RuntimeError(
            "No team configured. Set JIRA_TEAM (comma-separated usernames) in .env."
        )
    members = ", ".join(_team)
    jql = f"assignee in ({members})"
    if extra_jql:
        jql += f" AND ({extra_jql})"
    jql += " ORDER BY assignee, updated DESC"
    return _search(jql, max_results=max_results)


@mcp.tool
def jira_get_issue(issue_key: str, fields: str | None = None, raw: bool = False) -> dict[str, Any]:
    """Fetch a single issue by key (e.g. "PROJ-123").

    Args:
        issue_key: The issue key.
        fields: Optional comma-separated fields. Defaults to a compact set; pass "*all" for everything.
        raw: If True, return the full untrimmed Jira payload instead of the compact view.
    """
    params: dict[str, Any] = {}
    if fields:
        params["fields"] = fields
    issue = _request("GET", f"issue/{issue_key}", params=params)
    if raw:
        return issue
    result = _compact_issue(issue)
    desc = (issue.get("fields") or {}).get("description")
    if desc:
        result["description"] = desc
    return result


@mcp.tool
def jira_create_issue(
    project_key: str,
    summary: str,
    issue_type: str = "Task",
    description: str | None = None,
    priority: str | None = None,
    assignee: str | None = None,
    labels: list[str] | None = None,
) -> dict[str, Any]:
    """Create a new issue.

    Args:
        project_key: Project key the issue belongs to, e.g. "ABC".
        summary: Issue title.
        issue_type: Issue type name (Task, Bug, Story, ...). Defaults to "Task".
        description: Optional issue description.
        priority: Optional priority name (e.g. "High").
        assignee: Optional assignee username.
        labels: Optional list of labels.
    """
    fields: dict[str, Any] = {
        "project": {"key": project_key},
        "summary": summary,
        "issuetype": {"name": issue_type},
    }
    if description:
        fields["description"] = description
    if priority:
        fields["priority"] = {"name": priority}
    if assignee:
        fields["assignee"] = {"name": assignee}
    if labels:
        fields["labels"] = labels

    created = _request("POST", "issue", json={"fields": fields})
    key = created.get("key")
    return {
        "key": key,
        "url": f"{str(client().base_url).rstrip('/')}/browse/{key}",
    }


@mcp.tool
def jira_update_issue(issue_key: str, fields: dict[str, Any]) -> dict[str, Any]:
    """Update fields on an existing issue.

    Args:
        issue_key: The issue key, e.g. "PROJ-123".
        fields: A dict of Jira field updates in REST format, e.g.
            {"summary": "New title", "assignee": {"name": "jdoe"}, "labels": ["x"]}.
    """
    _request("PUT", f"issue/{issue_key}", json={"fields": fields})
    return {"key": issue_key, "updated": True}


@mcp.tool
def jira_add_comment(issue_key: str, body: str) -> dict[str, Any]:
    """Add a comment to an issue.

    Args:
        issue_key: The issue key.
        body: Comment text (Jira wiki markup supported).
    """
    data = _request("POST", f"issue/{issue_key}/comment", json={"body": body})
    return {"id": data.get("id"), "created": data.get("created")}


@mcp.tool
def jira_list_transitions(issue_key: str) -> dict[str, Any]:
    """List the workflow transitions currently available on an issue.

    Use this to discover the transition id/name to pass to jira_transition_issue.
    """
    data = _request("GET", f"issue/{issue_key}/transitions")
    return {
        "transitions": [
            {"id": t.get("id"), "name": t.get("name"), "to": (t.get("to") or {}).get("name")}
            for t in data.get("transitions", [])
        ]
    }


@mcp.tool
def jira_transition_issue(
    issue_key: str, transition: str, comment: str | None = None
) -> dict[str, Any]:
    """Move an issue through a workflow transition.

    Args:
        issue_key: The issue key.
        transition: The transition id, or its name (case-insensitive) as shown by jira_list_transitions.
        comment: Optional comment to add as part of the transition.
    """
    data = _request("GET", f"issue/{issue_key}/transitions")
    transitions = data.get("transitions", [])
    match = None
    for t in transitions:
        if transition == t.get("id") or transition.lower() == (t.get("name") or "").lower():
            match = t
            break
    if not match:
        available = ", ".join(f"{t.get('name')} ({t.get('id')})" for t in transitions)
        raise RuntimeError(
            f"No transition '{transition}' available on {issue_key}. Available: {available}"
        )

    payload: dict[str, Any] = {"transition": {"id": match["id"]}}
    if comment:
        payload["update"] = {"comment": [{"add": {"body": comment}}]}
    _request("POST", f"issue/{issue_key}/transitions", json=payload)
    return {"key": issue_key, "transitioned_to": (match.get("to") or {}).get("name")}


@mcp.tool
def jira_list_projects() -> dict[str, Any]:
    """List all projects visible to the authenticated user."""
    data = _request("GET", "project")
    return {
        "count": len(data),
        "projects": [
            {"key": p.get("key"), "name": p.get("name"), "id": p.get("id")} for p in data
        ],
    }


# --------------------------------------------------------------------------- #
# Entry point
# --------------------------------------------------------------------------- #
def _str2bool(v: str) -> bool:
    return str(v).strip().lower() in {"1", "true", "yes", "y", "on"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Custom Jira MCP server")
    parser.add_argument("--jira-url", default=os.environ.get("JIRA_URL"))
    parser.add_argument("--jira-username", default=os.environ.get("JIRA_USERNAME"))
    parser.add_argument("--jira-password", default=os.environ.get("JIRA_PASSWORD"))
    parser.add_argument(
        "--ssl-verify",
        default=os.environ.get("JIRA_SSL_VERIFY", "true"),
        help="Verify TLS certificate (true/false). Set false for self-signed certs.",
    )
    parser.add_argument(
        "--team",
        default=os.environ.get("JIRA_TEAM", ""),
        help="Comma-separated Jira usernames of your team (for jira_team_issues).",
    )
    args = parser.parse_args()

    missing = [
        n
        for n, v in [
            ("--jira-url", args.jira_url),
            ("--jira-username", args.jira_username),
            ("--jira-password", args.jira_password),
        ]
        if not v
    ]
    if missing:
        parser.error(f"Missing required option(s): {', '.join(missing)}")

    global _team
    _team = [u.strip() for u in args.team.split(",") if u.strip()]

    global _client
    _client = httpx.Client(
        base_url=args.jira_url.rstrip("/"),
        auth=(args.jira_username, args.jira_password),
        verify=_str2bool(args.ssl_verify),
        timeout=30.0,
        headers={"Accept": "application/json"},
    )

    mcp.run()  # stdio transport


if __name__ == "__main__":
    main()
