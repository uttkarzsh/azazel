import time
from typing import Any

import httpx
import jwt

API = "https://api.github.com"
HEADERS = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}


class GitHubApp:
    """Authenticates as the App, then mints short-lived per-installation tokens."""

    def __init__(self, app_id: str, private_key_pem: str) -> None:
        self.app_id, self.key = app_id, private_key_pem
        self._http = httpx.Client(base_url=API, headers=HEADERS, timeout=30)
        self._cache: dict[int, tuple[str, float]] = {}  # installation_id -> (token, expires_at)

    def _app_jwt(self) -> str:
        now = int(time.time())
        # iat is 60 s in the past to allow for clock skew
        claims = {"iat": now - 60, "exp": now + 9 * 60, "iss": self.app_id}
        return jwt.encode(claims, self.key, algorithm="RS256")

    def installation_token(self, installation_id: int) -> str:
        token, exp = self._cache.get(installation_id, ("", 0.0))
        if time.time() < exp - 300:  # reuse until 5 min before expiry (tokens last 1 h)
            return token
        r = self._http.post(
            f"/app/installations/{installation_id}/access_tokens",
            headers={"Authorization": f"Bearer {self._app_jwt()}"},
        )
        r.raise_for_status()
        token = r.json()["token"]
        self._cache[installation_id] = (token, time.time() + 3600)
        return token


class RepoClient:
    """The few GitHub REST calls Azazel needs. Also the IssueSource for issue_tools (Day 4)."""

    def __init__(self, token: str, repo: str) -> None:
        self.token, self.repo = token, repo
        self._http = httpx.Client(
            base_url=API, headers={**HEADERS, "Authorization": f"Bearer {token}"}, timeout=30
        )

    def _get(self, url: str, **params: Any) -> Any:
        r = self._http.get(url, params=params)
        r.raise_for_status()
        return r.json()

    def comment(self, issue: int, body: str) -> None:
        self._http.post(
            f"/repos/{self.repo}/issues/{issue}/comments", json={"body": body}
        ).raise_for_status()

    def add_labels(self, issue: int, labels: list[str]) -> None:
        self._http.post(
            f"/repos/{self.repo}/issues/{issue}/labels", json={"labels": labels}
        ).raise_for_status()

    def permission(self, user: str) -> str:
        """'admin' | 'maintain' | 'write' | 'triage' | 'read' | 'none'"""
        r = self._http.get(f"/repos/{self.repo}/collaborators/{user}/permission")
        if r.status_code == 404:
            return "none"
        r.raise_for_status()
        return r.json().get("role_name") or r.json()["permission"]

    def get_issue(self, number: int) -> dict[str, Any]:
        r = self._http.get(f"/repos/{self.repo}/issues/{number}")
        if r.status_code == 404:
            raise KeyError(number)
        r.raise_for_status()
        return r.json()

    def search_issues(self, query: str) -> list[dict[str, Any]]:
        # no colons: a "repo:other/name" in the query would search outside this repository
        # title and body only: by default GitHub also matches comments, our own guesses included
        q = f"repo:{self.repo} is:issue in:title,body {query.replace(':', ' ')}"
        return self._get("/search/issues", q=q, per_page=20)["items"]

    def issue_comments(self, number: int) -> list[dict[str, Any]]:
        return self._get(f"/repos/{self.repo}/issues/{number}/comments", per_page=100)
