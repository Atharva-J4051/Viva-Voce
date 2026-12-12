"""Typed domain exceptions for GitHub URL validation and safe repository ingestion."""

from __future__ import annotations

from typing import Any


class IngestionError(Exception):
    """Base error mapped cleanly to docs/API_CONTRACT.md ErrorResponse."""

    def __init__(
        self,
        *,
        code: str,
        status_code: int,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.status_code = status_code
        self.message = message
        self.details = details or {}
        super().__init__(message)


class InvalidGitHubUrlError(IngestionError):
    """Raised when the submitted repository URL is malformed or unsupported."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="INVALID_GITHUB_URL",
            status_code=400,
            message=message,
            details=details,
        )


class RepoNotFoundOrPrivateError(IngestionError):
    """Raised when the GitHub repository does not exist or requires authentication."""

    def __init__(
        self,
        message: str = "GitHub repository was not found or is private/inaccessible.",
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code="REPO_NOT_FOUND_OR_PRIVATE",
            status_code=404,
            message=message,
            details=details,
        )


class RepoTooLargeError(IngestionError):
    """Raised when a repository exceeds configured file-count or byte-size limits."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="REPO_TOO_LARGE",
            status_code=413,
            message=message,
            details=details,
        )


class IngestionTimeoutError(IngestionError):
    """Raised when shallow cloning exceeds the configured timeout."""

    def __init__(self, timeout_seconds: int) -> None:
        super().__init__(
            code="INGESTION_OR_LLM_TIMEOUT",
            status_code=504,
            message=f"Repository clone timed out after {timeout_seconds} seconds.",
            details={"timeout_seconds": timeout_seconds},
        )


class IngestionSecurityError(IngestionError):
    """Raised when path traversal or a symlink escape is detected inside a repository."""

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="UNSAFE_REPOSITORY_CONTENT",
            status_code=400,
            message=message,
            details=details,
        )


class RepoCloneFailedError(IngestionError):
    """Raised when git clone fails for an unexpected non-auth reason."""

    def __init__(
        self,
        message: str = "Failed to clone the public GitHub repository.",
        *,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(
            code="REPO_CLONE_FAILED",
            status_code=502,
            message=message,
            details=details,
        )
