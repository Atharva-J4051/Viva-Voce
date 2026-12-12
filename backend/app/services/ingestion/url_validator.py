"""Strict public GitHub repository URL validator for MVP ingestion."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlparse

from app.services.ingestion.errors import InvalidGitHubUrlError

_OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")
_REPO_RE = re.compile(r"^[A-Za-z0-9._-]+$")


@dataclass(frozen=True, slots=True)
class GitHubRepoRef:
    """Normalized public GitHub repository reference."""

    owner: str
    repo: str
    normalized_url: str
    clone_url: str


def validate_github_url(raw_url: str) -> GitHubRepoRef:
    """Validate and normalize a public GitHub URL (`https://github.com/<owner>/<repo>`).

    Rejects non-HTTPS schemes, non-github.com hosts, embedded credentials, ports,
    query strings, fragments, traversal segments, and extra subpaths.
    """
    if not isinstance(raw_url, str):
        raise InvalidGitHubUrlError("GitHub URL must be a string.")

    url = raw_url.strip()
    if not url:
        raise InvalidGitHubUrlError("GitHub URL must not be empty.")
    if any(ch.isspace() for ch in url) or "\x00" in url or "\\" in url:
        raise InvalidGitHubUrlError("GitHub URL contains invalid whitespace or characters.")

    parsed = urlparse(url)
    if parsed.scheme != "https":
        raise InvalidGitHubUrlError(
            "Only HTTPS public GitHub repository URLs (https://github.com/<owner>/<repo>) are supported."
        )

    if parsed.username is not None or parsed.password is not None:
        raise InvalidGitHubUrlError("GitHub URL must not include embedded credentials.")

    if parsed.port is not None:
        raise InvalidGitHubUrlError("GitHub URL must not include an explicit port.")

    if parsed.netloc.lower() != "github.com":
        raise InvalidGitHubUrlError(
            "Only repositories hosted on https://github.com are supported."
        )

    if parsed.params or parsed.query or parsed.fragment:
        raise InvalidGitHubUrlError(
            "GitHub URL must not contain query parameters, params, or fragments."
        )

    raw_segments = [seg for seg in parsed.path.split("/") if seg != ""]
    if len(raw_segments) != 2:
        raise InvalidGitHubUrlError(
            "GitHub URL must point directly to a repository: https://github.com/<owner>/<repo>."
        )

    owner, repo_raw = raw_segments
    if owner in {".", ".."} or repo_raw in {".", ".."}:
        raise InvalidGitHubUrlError("GitHub URL contains invalid path segments.")

    if not _OWNER_RE.match(owner):
        raise InvalidGitHubUrlError("Invalid GitHub owner name in repository URL.")

    repo = repo_raw[:-4] if repo_raw.endswith(".git") and len(repo_raw) > 4 else repo_raw
    if repo in {".", "..", ".git"} or not _REPO_RE.match(repo):
        raise InvalidGitHubUrlError("Invalid GitHub repository name in URL.")

    normalized_url = f"https://github.com/{owner}/{repo}"
    clone_url = f"{normalized_url}.git"
    return GitHubRepoRef(
        owner=owner,
        repo=repo,
        normalized_url=normalized_url,
        clone_url=clone_url,
    )
