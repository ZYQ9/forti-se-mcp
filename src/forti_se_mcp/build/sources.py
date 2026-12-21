"""Fetch the three grabber repos (read-only consumers of their published output)."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path

OWNER = "ZYQ9"
REPOS = {
    "og": "og-grabber",
    "ds": "ds-grabber",
    "ag": "ag-grabber",
}
# Only these folders are needed; sparse checkout keeps ds-grabber's 300 MB of PDFs out.
SPARSE = {
    "og": ["fortinet_ordering_guides"],
    "ds": ["data"],
    "ag": ["admin_guides"],
}


@dataclass
class Source:
    key: str
    repo: str
    path: Path
    sha: str
    commit_date: str

    @property
    def url(self) -> str:
        return f"https://github.com/{OWNER}/{self.repo}"


def _git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True,
                          text=True).stdout.strip()


def fetch(key: str, cache: Path, local: Path | None = None) -> Source:
    """Clone or update one source. ``local`` uses an existing checkout as is."""
    repo = REPOS[key]
    if local is not None:
        path = local
    else:
        path = cache / repo
        url = f"https://github.com/{OWNER}/{repo}.git"
        if not (path / ".git").exists():
            cache.mkdir(parents=True, exist_ok=True)
            _git("clone", "--depth", "1", "--filter=blob:none", "--sparse", url, str(path))
            _git("sparse-checkout", "set", *SPARSE[key], cwd=path)
        else:
            _git("fetch", "--depth", "1", "origin", "HEAD", cwd=path)
            _git("reset", "--hard", "FETCH_HEAD", cwd=path)
    sha = _git("rev-parse", "HEAD", cwd=path)
    date = _git("log", "-1", "--format=%cI", cwd=path)
    return Source(key, repo, path, sha, date)


def remote_heads(token: str | None = None) -> dict[str, str]:
    """HEAD commit SHA of each source repo, from the GitHub API (no clone)."""
    import httpx

    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    out = {}
    with httpx.Client(timeout=30, headers=headers) as http:
        for key, repo in REPOS.items():
            r = http.get(f"https://api.github.com/repos/{OWNER}/{repo}/commits/HEAD")
            r.raise_for_status()
            out[key] = r.json()["sha"]
    return out
