"""Tests for strict public GitHub URL validation."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services.ingestion.errors import InvalidGitHubUrlError
from app.services.ingestion.url_validator import validate_github_url


@pytest.mark.parametrize(
    ("raw_url", "expected_normalized", "expected_clone"),
    [
        (
            "https://github.com/octocat/Hello-World",
            "https://github.com/octocat/Hello-World",
            "https://github.com/octocat/Hello-World.git",
        ),
        (
            "  https://github.com/Atharva-J4051/Viva-Voce/  ",
            "https://github.com/Atharva-J4051/Viva-Voce",
            "https://github.com/Atharva-J4051/Viva-Voce.git",
        ),
        (
            "https://github.com/my-org/repo.name.git",
            "https://github.com/my-org/repo.name",
            "https://github.com/my-org/repo.name.git",
        ),
        (
            "https://GITHUB.COM/owner123/project_1",
            "https://github.com/owner123/project_1",
            "https://github.com/owner123/project_1.git",
        ),
    ],
)
def test_valid_github_urls(
    raw_url: str,
    expected_normalized: str,
    expected_clone: str,
) -> None:
    ref = validate_github_url(raw_url)
    assert ref.normalized_url == expected_normalized
    assert ref.clone_url == expected_clone


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "http://github.com/owner/repo",
        "git://github.com/owner/repo.git",
        "ssh://git@github.com/owner/repo.git",
        "file:///tmp/local-repo",
        "https://gitlab.com/owner/repo",
        "https://bitbucket.org/owner/repo",
        "https://raw.githubusercontent.com/owner/repo",
        "https://github.com.evil.com/owner/repo",
        "https://www.github.com/owner/repo",
        "https://user:token@github.com/owner/repo",
        "https://token@github.com/owner/repo",
        "https://github.com:443/owner/repo",
        "https://github.com/owner",
        "https://github.com/owner/repo/tree/main",
        "https://github.com/owner/repo/blob/main/app.py",
        "https://github.com/owner/repo?tab=readme",
        "https://github.com/owner/repo#readme",
        "https://github.com/../repo",
        "https://github.com/owner/..",
        "https://github.com/owner/.git",
        "https://github.com/owner/repo with spaces",
        "https://github.com/owner\\repo/test",
    ],
)
def test_invalid_github_urls_are_rejected(bad_url: str) -> None:
    with pytest.raises(InvalidGitHubUrlError) as exc_info:
        validate_github_url(bad_url)
    assert exc_info.value.code == "INVALID_GITHUB_URL"
    assert exc_info.value.status_code == 400
