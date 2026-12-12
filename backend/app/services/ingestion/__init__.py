"""Safe public GitHub repository URL validation and isolated ingestion."""

from app.services.ingestion.errors import (
    IngestionError,
    IngestionSecurityError,
    IngestionTimeoutError,
    InvalidGitHubUrlError,
    RepoCloneFailedError,
    RepoNotFoundOrPrivateError,
    RepoTooLargeError,
)
from app.services.ingestion.repo_ingestor import (
    IGNORED_DIRS,
    IngestedFile,
    IngestedRepository,
    IngestionLimits,
    ingest_github_repository,
    resolve_safe_repo_path,
    scan_repository_directory,
)
from app.services.ingestion.url_validator import GitHubRepoRef, validate_github_url

__all__ = [
    "GitHubRepoRef",
    "IGNORED_DIRS",
    "IngestedFile",
    "IngestedRepository",
    "IngestionError",
    "IngestionLimits",
    "IngestionSecurityError",
    "IngestionTimeoutError",
    "InvalidGitHubUrlError",
    "RepoCloneFailedError",
    "RepoNotFoundOrPrivateError",
    "RepoTooLargeError",
    "ingest_github_repository",
    "resolve_safe_repo_path",
    "scan_repository_directory",
    "validate_github_url",
]
