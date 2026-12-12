"""Safe isolated public GitHub cloning, filtering, path safety, and temp cleanup."""

from __future__ import annotations

import io
import logging
import os
import shutil
import stat
import subprocess
import tempfile
import zipfile
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import httpx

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


def _normalize_zip_entry_parts(raw_name: str, *, strip_root_prefix: bool) -> list[str] | None:
    """Validate and normalize a zip archive entry path without writing outside root."""
    if not raw_name or "\x00" in raw_name or "\\" in raw_name:
        raise IngestionSecurityError("Repository archive contains unsafe path characters.")
    if raw_name.startswith("/"):
        raise IngestionSecurityError("Repository archive contains an absolute path.")

    parts = [part for part in PurePosixPath(raw_name).parts if part not in {"", "."}]
    if any(part == ".." for part in parts):
        raise IngestionSecurityError("Repository archive contains path traversal segments.")
    if parts and ":" in parts[0]:
        raise IngestionSecurityError("Repository archive contains a drive-qualified path.")

    if strip_root_prefix:
        parts = parts[1:]
    if not parts:
        return None
    return parts


def _extract_github_zipball(
    archive_bytes: bytes,
    clone_dir: Path,
    *,
    limits: IngestionLimits,
) -> int:
    """Safely extract filtered text files from a GitHub zipball into `clone_dir`.

    Returns the count of oversized files skipped before extraction.
    """
    skipped_oversized = 0
    seen_file_count = 0
    total_extracted_bytes = 0
    clone_dir.mkdir(parents=True, exist_ok=True)

    try:
        with zipfile.ZipFile(io.BytesIO(archive_bytes)) as zf:
            infos = zf.infolist()
            top_prefixes = {
                PurePosixPath(info.filename).parts[0]
                for info in infos
                if info.filename and not info.filename.startswith("/") and PurePosixPath(info.filename).parts
            }
            strip_root_prefix = len(top_prefixes) == 1

            for info in infos:
                # Detect symlink entries in Unix mode bits of external_attr
                unix_mode = (info.external_attr >> 16) & 0o170000
                if unix_mode == 0o120000:
                    raise IngestionSecurityError(
                        "Repository archive contains a symlink entry."
                    )

                if info.is_dir():
                    continue

                parts = _normalize_zip_entry_parts(
                    info.filename, strip_root_prefix=strip_root_prefix
                )
                if not parts:
                    continue

                if any(part in IGNORED_DIRS for part in parts[:-1]):
                    continue

                filename = parts[-1]
                if _is_ignored_file(filename):
                    continue

                seen_file_count += 1
                if seen_file_count > limits.max_file_count:
                    raise RepoTooLargeError(
                        f"Repository exceeds maximum allowed file count ({limits.max_file_count}).",
                        details={"max_file_count": limits.max_file_count},
                    )

                if info.file_size > limits.max_file_bytes:
                    skipped_oversized += 1
                    continue

                if total_extracted_bytes + info.file_size > limits.max_total_bytes:
                    raise RepoTooLargeError(
                        f"Repository exceeds maximum total size limit ({limits.max_total_bytes} bytes).",
                        details={"max_total_bytes": limits.max_total_bytes},
                    )

                rel_posix = "/".join(parts)
                dest_path = resolve_safe_repo_path(clone_dir, rel_posix)
                dest_path.parent.mkdir(parents=True, exist_ok=True)

                with zf.open(info, "r") as src:
                    data = src.read(limits.max_file_bytes + 1)
                if len(data) > limits.max_file_bytes:
                    skipped_oversized += 1
                    continue

                total_extracted_bytes += len(data)
                dest_path.write_bytes(data)
    except zipfile.BadZipFile as exc:
        raise RepoCloneFailedError("Downloaded repository archive was invalid.") from exc

    return skipped_oversized


def _ingest_via_github_zipball(
    repo_ref: GitHubRepoRef,
    clone_dir: Path,
    *,
    limits: IngestionLimits,
    http_client_factory: Callable[..., httpx.Client] = httpx.Client,
) -> IngestedRepository:
    """Download and scan a public GitHub repo zipball when `git` CLI is unavailable."""
    zip_url = f"https://api.github.com/repos/{repo_ref.owner}/{repo_ref.repo}/zipball"
    max_archive_bytes = max(limits.max_total_bytes * 5, 25_000_000)

    try:
        with http_client_factory(
            follow_redirects=True,
            timeout=limits.clone_timeout_seconds,
        ) as client:
            resp = client.get(
                zip_url,
                headers={
                    "Accept": "application/vnd.github+json",
                    "User-Agent": "VivaVoce-AI",
                },
            )
    except httpx.TimeoutException as exc:
        logger.warning("GitHub zipball download timed out for %s", repo_ref.normalized_url)
        raise IngestionTimeoutError(limits.clone_timeout_seconds) from exc
    except httpx.HTTPError as exc:
        logger.warning("GitHub zipball HTTP error for %s", repo_ref.normalized_url)
        raise RepoCloneFailedError("Failed to download public GitHub repository archive.") from exc

    if resp.status_code in {401, 403, 404}:
        raise RepoNotFoundOrPrivateError()
    if resp.status_code != 200:
        raise RepoCloneFailedError()

    archive_bytes = resp.content
    if len(archive_bytes) > max_archive_bytes:
        raise RepoTooLargeError(
            f"Repository archive exceeds maximum allowed download size ({max_archive_bytes} bytes).",
            details={"max_archive_bytes": max_archive_bytes},
        )

    skipped_oversized = _extract_github_zipball(archive_bytes, clone_dir, limits=limits)
    ingested = scan_repository_directory(
        clone_dir,
        repo_url=repo_ref.normalized_url,
        limits=limits,
    )
    if skipped_oversized > 0:
        combined_warnings = list(ingested.warnings)
        combined_warnings.append(
            f"Skipped {skipped_oversized} file(s) exceeding {limits.max_file_bytes} bytes."
        )
        ingested = IngestedRepository(
            repo_url=ingested.repo_url,
            default_branch=ingested.default_branch,
            files=ingested.files,
            skipped_files_count=ingested.skipped_files_count + skipped_oversized,
            skipped_oversized_count=ingested.skipped_oversized_count + skipped_oversized,
            warnings=combined_warnings,
        )
    return ingested


def ingest_github_repository(
    raw_url: str,
    *,
    limits: IngestionLimits | None = None,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
    http_client_factory: Callable[..., httpx.Client] = httpx.Client,
) -> IngestedRepository:
    """Validate URL, clone (or zipball-fetch if git unavailable) into isolated temp dir, filter, and clean up."""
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
        use_zipball_fallback = runner is subprocess.run and shutil.which("git") is None
        if not use_zipball_fallback:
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
            except FileNotFoundError:
                use_zipball_fallback = True
            except subprocess.TimeoutExpired as exc:
                logger.warning("Git clone timed out for %s", repo_ref.normalized_url)
                raise IngestionTimeoutError(active_limits.clone_timeout_seconds) from exc
            except OSError as exc:
                logger.error("Git executable error during ingestion for %s", repo_ref.normalized_url)
                raise RepoCloneFailedError("Git client failed to execute clone command.") from exc

        if use_zipball_fallback:
            ingested = _ingest_via_github_zipball(
                repo_ref,
                clone_dir,
                limits=active_limits,
                http_client_factory=http_client_factory,
            )
            logger.info(
                "Ingested public repository via zipball %s (kept=%d, skipped=%d, oversized=%d)",
                repo_ref.normalized_url,
                len(ingested.files),
                ingested.skipped_files_count,
                ingested.skipped_oversized_count,
            )
            return ingested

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
