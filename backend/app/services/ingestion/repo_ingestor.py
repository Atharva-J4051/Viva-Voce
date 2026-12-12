"""Safe isolated public GitHub cloning, filtering, path safety, and temp cleanup."""

from __future__ import annotations

import logging
import os
import shutil
import stat
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from app.services.ingestion.errors import (
    IngestionSecurityError,
    IngestionTimeoutError,
    RepoCloneFailedError,
    RepoNotFoundOrPrivateError,
    RepoTooLargeError,
)
from app.services.ingestion.url_validator import GitHubRepoRef, validate_github_url

logger = logging.getLogger(__name__)

IGNORED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        "vendor",
        "dist",
        "build",
        ".venv",
        "venv",
        "env",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".next",
        ".nuxt",
        "coverage",
        "htmlcov",
        "target",
        "out",
        ".idea",
        ".vscode",
    }
)

IGNORED_FILENAMES: frozenset[str] = frozenset(
    {
        "package-lock.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "poetry.lock",
        "pipfile.lock",
        "uv.lock",
        "cargo.lock",
        "gemfile.lock",
        "composer.lock",
        "go.sum",
        ".ds_store",
        "thumbs.db",
    }
)

IGNORED_SUFFIXES: tuple[str, ...] = (
    ".min.js",
    ".min.css",
    ".bundle.js",
    ".chunk.js",
    ".map",
)

IGNORED_EXTENSIONS: frozenset[str] = frozenset(
    {
        # Compiled / binary / libraries
        ".pyc",
        ".pyo",
        ".pyd",
        ".so",
        ".dll",
        ".dylib",
        ".exe",
        ".bin",
        ".class",
        ".jar",
        ".war",
        ".o",
        ".a",
        ".obj",
        ".lib",
        ".wasm",
        # Archives
        ".zip",
        ".tar",
        ".gz",
        ".tgz",
        ".bz2",
        ".xz",
        ".7z",
        ".rar",
        # Media / images / fonts / docs
        ".png",
        ".jpg",
        ".jpeg",
        ".gif",
        ".webp",
        ".svg",
        ".ico",
        ".bmp",
        ".tiff",
        ".mp3",
        ".wav",
        ".ogg",
        ".flac",
        ".mp4",
        ".mov",
        ".avi",
        ".mkv",
        ".webm",
        ".pdf",
        ".woff",
        ".woff2",
        ".ttf",
        ".eot",
        ".otf",
        # Databases / serialized ML / binary data
        ".db",
        ".sqlite",
        ".sqlite3",
        ".pkl",
        ".pickle",
        ".parquet",
        ".npy",
        ".npz",
        ".pt",
        ".pth",
        ".onnx",
        ".safetensors",
    }
)

_PRIVATE_OR_MISSING_MARKERS: tuple[str, ...] = (
    "repository not found",
    "not found",
    "could not read username",
    "authentication failed",
    "terminal prompts disabled",
    "permission denied",
    "access denied",
    "returned error: 403",
    "returned error: 404",
    "requested url returned error: 401",
)


@dataclass(frozen=True, slots=True)
class IngestionLimits:
    """Safety thresholds enforced during repository cloning and scanning."""

    clone_timeout_seconds: int = 45
    max_file_count: int = 500
    max_file_bytes: int = 200_000
    max_total_bytes: int = 10_000_000


@dataclass(frozen=True, slots=True)
class IngestedFile:
    """Safe in-memory representation of one filtered repository text file."""

    relative_path: str
    size_bytes: int
    line_count: int
    content: str


@dataclass(frozen=True, slots=True)
class IngestedRepository:
    """Filtered repository metadata and text contents with no server filesystem paths."""

    repo_url: str
    default_branch: str | None
    files: list[IngestedFile] = field(default_factory=list)
    skipped_files_count: int = 0
    skipped_oversized_count: int = 0
    warnings: list[str] = field(default_factory=list)


def resolve_safe_repo_path(repo_root: Path, relative_path: str) -> Path:
    """Normalize a relative path and verify it stays strictly within `repo_root`.

    Rejects null bytes, absolute paths, drive prefixes, `..` traversal, and any
    symlink component that resolves outside `repo_root`.
    """
    if not isinstance(relative_path, str) or not relative_path.strip():
        raise IngestionSecurityError("Relative path must not be empty.")
    if "\x00" in relative_path:
        raise IngestionSecurityError("Relative path must not contain null bytes.")
    if relative_path.startswith("/") or relative_path.startswith("\\"):
        raise IngestionSecurityError("Absolute paths are not permitted inside repository.")

    normalized_posix = relative_path.replace("\\", "/")
    first_segment = normalized_posix.split("/", 1)[0]
    if ":" in first_segment:
        raise IngestionSecurityError("Drive-qualified paths are not permitted inside repository.")

    parts = normalized_posix.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise IngestionSecurityError(
            "Path traversal or empty/dot segments are not permitted inside repository."
        )

    root_resolved = repo_root.resolve()
    current = root_resolved
    for part in parts:
        current = current / part
        if current.is_symlink():
            target_resolved = current.resolve()
            if not target_resolved.is_relative_to(root_resolved):
                raise IngestionSecurityError(
                    "Symlink target escapes the isolated repository root."
                )

    candidate_resolved = (root_resolved.joinpath(*parts)).resolve()
    if not candidate_resolved.is_relative_to(root_resolved):
        raise IngestionSecurityError("Resolved path escapes the isolated repository root.")
    return candidate_resolved


def _is_ignored_file(filename: str) -> bool:
    lower = filename.lower()
    if lower in IGNORED_FILENAMES:
        return True
    if any(lower.endswith(suffix) for suffix in IGNORED_SUFFIXES):
        return True
    ext = Path(lower).suffix
    return ext in IGNORED_EXTENSIONS


def _read_default_branch_from_git_dir(clone_dir: Path) -> str | None:
    head_file = clone_dir / ".git" / "HEAD"
    try:
        if not head_file.is_file() or head_file.is_symlink():
            return None
        raw = head_file.read_text(encoding="utf-8", errors="ignore").strip()
        prefix = "ref: refs/heads/"
        if raw.startswith(prefix):
            branch = raw[len(prefix) :].strip()
            return branch or None
    except OSError:
        return None
    return None


def _ensure_no_escaping_symlink(entry_path: Path, root_resolved: Path) -> bool:
    """Return True if `entry_path` is a symlink (safe if internal, raises if escaping)."""
    if not entry_path.is_symlink():
        return False
    target_resolved = entry_path.resolve()
    if not target_resolved.is_relative_to(root_resolved):
        raise IngestionSecurityError(
            "Repository contains a symlink pointing outside the clone root."
        )
    return True


def scan_repository_directory(
    clone_dir: Path,
    *,
    repo_url: str,
    limits: IngestionLimits | None = None,
) -> IngestedRepository:
    """Filter and load safe bounded text files from a cloned directory.

    Never executes repository code and never includes server filesystem paths
    in the returned `IngestedRepository`.
    """
    active_limits = limits or IngestionLimits()
    root_resolved = clone_dir.resolve()
    default_branch = _read_default_branch_from_git_dir(clone_dir)

    kept_files: list[IngestedFile] = []
    skipped_files_count = 0
    skipped_oversized_count = 0
    seen_file_count = 0
    total_kept_bytes = 0
    warnings: list[str] = []

    for dirpath_str, dirnames, filenames in os.walk(clone_dir, topdown=True, followlinks=False):
        dirpath = Path(dirpath_str)

        kept_dirnames: list[str] = []
        for dname in sorted(dirnames):
            if dname in IGNORED_DIRS:
                continue
            subdir = dirpath / dname
            if _ensure_no_escaping_symlink(subdir, root_resolved):
                skipped_files_count += 1
                continue
            kept_dirnames.append(dname)
        dirnames[:] = kept_dirnames

        for fname in sorted(filenames):
            file_path = dirpath / fname
            if _ensure_no_escaping_symlink(file_path, root_resolved):
                skipped_files_count += 1
                continue

            if _is_ignored_file(fname):
                skipped_files_count += 1
                continue

            seen_file_count += 1
            if seen_file_count > active_limits.max_file_count:
                raise RepoTooLargeError(
                    f"Repository exceeds maximum allowed file count ({active_limits.max_file_count}).",
                    details={"max_file_count": active_limits.max_file_count},
                )

            rel_posix = file_path.relative_to(clone_dir).as_posix()
            safe_path = resolve_safe_repo_path(clone_dir, rel_posix)

            try:
                size_bytes = safe_path.stat().st_size
            except OSError:
                skipped_files_count += 1
                continue

            if size_bytes > active_limits.max_file_bytes:
                skipped_files_count += 1
                skipped_oversized_count += 1
                continue

            if total_kept_bytes + size_bytes > active_limits.max_total_bytes:
                raise RepoTooLargeError(
                    f"Repository exceeds maximum total size limit ({active_limits.max_total_bytes} bytes).",
                    details={"max_total_bytes": active_limits.max_total_bytes},
                )

            try:
                raw_bytes = safe_path.read_bytes()
            except OSError:
                skipped_files_count += 1
                continue

            if b"\x00" in raw_bytes:
                skipped_files_count += 1
                continue

            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                skipped_files_count += 1
                continue

            total_kept_bytes += len(raw_bytes)
            line_count = len(text.splitlines())
            kept_files.append(
                IngestedFile(
                    relative_path=rel_posix,
                    size_bytes=len(raw_bytes),
                    line_count=line_count,
                    content=text,
                )
            )

    if skipped_oversized_count > 0:
        warnings.append(
            f"Skipped {skipped_oversized_count} file(s) exceeding "
            f"{active_limits.max_file_bytes} bytes."
        )

    return IngestedRepository(
        repo_url=repo_url,
        default_branch=default_branch,
        files=kept_files,
        skipped_files_count=skipped_files_count,
        skipped_oversized_count=skipped_oversized_count,
        warnings=warnings,
    )


def _handle_remove_readonly(func: Callable[[str], None], path: str, _exc: object) -> None:
    """Clear read-only flags (common in Windows `.git/objects`) and retry removal."""
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except OSError:
        pass


def _cleanup_temp_dir(temp_dir: Path) -> None:
    if temp_dir.exists():
        shutil.rmtree(temp_dir, onexc=_handle_remove_readonly)


def _classify_git_clone_failure(stderr: str) -> Exception:
    lower = stderr.lower()
    if any(marker in lower for marker in _PRIVATE_OR_MISSING_MARKERS):
        return RepoNotFoundOrPrivateError()
    return RepoCloneFailedError()


def ingest_github_repository(
    raw_url: str,
    *,
    limits: IngestionLimits | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> IngestedRepository:
    """Validate URL, shallow-clone public repo into an isolated temp dir, filter, and clean up."""
    repo_ref: GitHubRepoRef = validate_github_url(raw_url)
    active_limits = limits or IngestionLimits()

    temp_dir = Path(tempfile.mkdtemp(prefix="vivavoce_repo_"))
    clone_dir = temp_dir / "repo"

    git_env = os.environ.copy()
    git_env["GIT_TERMINAL_PROMPT"] = "0"
    git_env["GIT_ASKPASS"] = ""
    git_env["GCM_INTERACTIVE"] = "never"

    cmd = [
        "git",
        "clone",
        "--depth",
        "1",
        "--single-branch",
        "--no-tags",
        "-c",
        "core.symlinks=false",
        "--",
        repo_ref.clone_url,
        str(clone_dir),
    ]

    try:
        try:
            proc = runner(
                cmd,
                shell=False,
                capture_output=True,
                text=True,
                timeout=active_limits.clone_timeout_seconds,
                env=git_env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            logger.warning("Git clone timed out for %s", repo_ref.normalized_url)
            raise IngestionTimeoutError(active_limits.clone_timeout_seconds) from exc
        except OSError as exc:
            logger.error("Git executable error during ingestion for %s", repo_ref.normalized_url)
            raise RepoCloneFailedError("Git client failed to execute clone command.") from exc

        if proc.returncode != 0:
            logger.warning(
                "Git clone failed for %s with exit code %s",
                repo_ref.normalized_url,
                proc.returncode,
            )
            raise _classify_git_clone_failure(proc.stderr or "")

        ingested = scan_repository_directory(
            clone_dir,
            repo_url=repo_ref.normalized_url,
            limits=active_limits,
        )
        logger.info(
            "Ingested public repository %s (kept=%d, skipped=%d, oversized=%d)",
            repo_ref.normalized_url,
            len(ingested.files),
            ingested.skipped_files_count,
            ingested.skipped_oversized_count,
        )
        return ingested
    finally:
        _cleanup_temp_dir(temp_dir)
