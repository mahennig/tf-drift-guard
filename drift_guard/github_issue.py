"""Ein GitHub-Issue pro Stack: anlegen, aktualisieren, schließen.

Das Issue wird über einen unsichtbaren Marker im Body gefunden
(``<!-- drift-guard:stack=NAME -->``) plus Label ``drift``. Damit entstehen
keine Duplikate, auch wenn jemand den Titel ändert.

Verhalten pro Lauf:

- Drift, kein Issue vorhanden  -> Issue anlegen.
- Drift, Issue offen           -> Body und Schweregrad-Label aktualisieren.
- Drift, Issue geschlossen     -> wieder öffnen und aktualisieren.
- Kein Drift, Issue offen      -> Kommentar und schließen.
- Kein Drift, kein offenes     -> nichts tun.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Protocol

from .classify import Result
from .report import issue_marker, render_markdown

BASE_LABEL = "drift"
SEVERITY_LABEL_PREFIX = "drift:"


class GitHubClient(Protocol):
    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any: ...


class RestClient:
    """Minimaler GitHub-REST-Client auf Basis der Standardbibliothek."""

    def __init__(self, token: str, api_url: str = "https://api.github.com") -> None:
        self.token = token
        self.api_url = api_url.rstrip("/")

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.api_url + path, data=data, method=method)
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        req.add_header("User-Agent", "tf-drift-guard")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:500]
            raise RuntimeError(f"GitHub API {method} {path} -> {e.code}: {detail}") from e
        return json.loads(raw) if raw else None


def find_issue(client: GitHubClient, repo: str, stack: str) -> dict[str, Any] | None:
    """Neuestes Issue (offen oder geschlossen) mit dem Marker des Stacks."""
    marker = issue_marker(stack)
    page = 1
    while True:
        items = client.request(
            "GET",
            f"/repos/{repo}/issues?labels={BASE_LABEL}&state=all"
            f"&sort=updated&direction=desc&per_page=100&page={page}",
        )
        if not items:
            return None
        for issue in items:
            if "pull_request" in issue:
                continue
            if marker in (issue.get("body") or ""):
                return issue
        if len(items) < 100:
            return None
        page += 1


def _labels(issue: dict[str, Any], severity: str) -> list[str]:
    keep = [
        lbl["name"] if isinstance(lbl, dict) else lbl
        for lbl in issue.get("labels", [])
    ]
    keep = [n for n in keep if not n.startswith(SEVERITY_LABEL_PREFIX) and n != BASE_LABEL]
    return [BASE_LABEL, SEVERITY_LABEL_PREFIX + severity, *keep]


def title_for(result: Result) -> str:
    return f"Drift im Stack {result.stack} ({result.max_severity})"


def sync_issue(
    client: GitHubClient,
    repo: str,
    result: Result,
    *,
    run_url: str | None = None,
    timestamp: str | None = None,
) -> tuple[str, int | None]:
    """Gleicht das Issue des Stacks mit dem Ergebnis ab.

    Rückgabe: (Aktion, Issue-Nummer). Aktion ist created, updated, reopened,
    closed oder noop.
    """
    issue = find_issue(client, repo, result.stack)
    body = render_markdown(result, run_url=run_url, timestamp=timestamp)

    if not result.has_drift:
        if issue and issue.get("state") == "open":
            n = issue["number"]
            client.request(
                "POST",
                f"/repos/{repo}/issues/{n}/comments",
                {"body": "Kein Drift mehr erkannt. Issue wird geschlossen."
                 + (f" ([Lauf]({run_url}))" if run_url else "")},
            )
            client.request(
                "PATCH",
                f"/repos/{repo}/issues/{n}",
                {"state": "closed", "state_reason": "completed", "body": body},
            )
            return "closed", n
        return "noop", issue["number"] if issue else None

    if issue is None:
        created = client.request(
            "POST",
            f"/repos/{repo}/issues",
            {
                "title": title_for(result),
                "body": body,
                "labels": [BASE_LABEL, SEVERITY_LABEL_PREFIX + result.max_severity],
            },
        )
        return "created", created["number"]

    n = issue["number"]
    patch: dict[str, Any] = {
        "title": title_for(result),
        "body": body,
        "labels": _labels(issue, result.max_severity),
    }
    action = "updated"
    if issue.get("state") != "open":
        patch["state"] = "open"
        action = "reopened"
    client.request("PATCH", f"/repos/{repo}/issues/{n}", patch)
    return action, n


def client_from_env() -> tuple[RestClient, str]:
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        raise RuntimeError("GITHUB_TOKEN und GITHUB_REPOSITORY müssen gesetzt sein")
    api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
    return RestClient(token, api), repo


def run_url_from_env() -> str | None:
    server = os.environ.get("GITHUB_SERVER_URL")
    repo = os.environ.get("GITHUB_REPOSITORY")
    run_id = os.environ.get("GITHUB_RUN_ID")
    if server and repo and run_id:
        return f"{server}/{repo}/actions/runs/{run_id}"
    return None
