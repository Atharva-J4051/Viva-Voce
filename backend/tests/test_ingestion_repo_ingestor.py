"""Tests for safe isolated repository cloning, filtering, limits, path safety, and cleanup."""

from __future__ import annotations

import io
import os
import stat
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import patch

import httpx
import pytest

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services.ingestion.errors import (
    IngestionSecurityError,
    IngestionTimeoutError,
    RepoCloneFailedError,
    RepoNotFoundOrPrivateError,
    RepoTooLargeError,
)
from app.services.ingestion.repo_ingestor import (
    IngestionLimits,
    ingest_github_repository,
    resolve_safe_repo_path,
    scan_repository_directory,
)


def _create_file(path: Path, content: str | bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")


def test_ingest_mocks_subprocess_without_shell_and_cleans_temp_dir(tmp_path: Path) -> None:
    captured_cmds: list[list[str]] = []
    captured_kwargs: list[dict] = []
    created_temp_dirs: list[Path] = []

    def fake_mkdtemp(prefix: str = "") -> str:
        d = tmp_path / f"{prefix}isolated"
        d.mkdir(parents=True, exist_ok=True)
        created_temp_dirs.append(d)
        return str(d)

    def fake_runner(cmd: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
        captured_cmds.append(cmd)
        captured_kwargs.append(kwargs)
        clone_target = Path(cmd[-1])
        _create_file(clone_target / ".git" / "HEAD", "ref: refs/heads/main\n")
        readonly_git_obj = clone_target / ".git" / "objects" / "pack" / "pack-test.idx"
        _create_file(readonly_git_obj, b"PACK")
        os.chmod(readonly_git_obj, stat.S_IREAD)
        _create_file(clone_target / "app" / "main.py", "def hello():\n    return 'hi'\n")
        _create_file(clone_target / "README.md", "# Demo Repo\n")
        return subprocess.CompletedProcess(args=cmd, returncode=0, stdout="", stderr="")

    with patch("app.services.ingestion.repo_ingestor.tempfile.mkdtemp", side_effect=fake_mkdtemp):
        result = ingest_github_repository(
            "https://github.com/example-org/demo-repo",
            runner=fake_runner,
        )

    assert len(captured_cmds) == 1
    assert captured_kwargs[0]["shell"] is False
    assert "--depth" in captured_cmds[0]
    assert "https://github.com/example-org/demo-repo.git" in captured_cmds[0]
    assert result.repo_url == "https://github.com/example-org/demo-repo"
    assert result.default_branch == "main"
    assert [f.relative_path for f in result.files] == ["README.md", "app/main.py"]
    assert all(str(tmp_path) not in f.relative_path for f in result.files)
    assert created_temp_dirs and not created_temp_dirs[0].exists()


def test_clone_timeout_raises_504_and_cleans_up_temp_dir(tmp_path: Path) -> None:
    created_temp_dirs: list[Path] = []

    def fake_mkdtemp(prefix: str = "") -> str:
        d = tmp_path / f"{prefix}timeout"
        d.mkdir(parents=True, exist_ok=True)
        created_temp_dirs.append(d)
        return str(d)

    def timeout_runner(cmd: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
        clone_target = Path(cmd[-1])
        _create_file(clone_target / "partial.py", "x = 1\n")
        raise subprocess.TimeoutExpired(cmd=cmd, timeout=kwargs["timeout"])

    with patch("app.services.ingestion.repo_ingestor.tempfile.mkdtemp", side_effect=fake_mkdtemp):
        with pytest.raises(IngestionTimeoutError) as exc_info:
            ingest_github_repository(
                "https://github.com/example-org/slow-repo",
                limits=IngestionLimits(clone_timeout_seconds=10),
                runner=timeout_runner,
            )

    assert exc_info.value.status_code == 504
    assert exc_info.value.code == "INGESTION_OR_LLM_TIMEOUT"
    assert created_temp_dirs and not created_temp_dirs[0].exists()


@pytest.mark.parametrize(
    ("stderr_text", "expected_exc", "expected_status", "expected_code"),
    [
        (
            "remote: Repository not found.\nfatal: repository 'https://github.com/a/b.git/' not found",
            RepoNotFoundOrPrivateError,
            404,
            "REPO_NOT_FOUND_OR_PRIVATE",
        ),
        (
            "fatal: could not read Username for 'https://github.com': terminal prompts disabled",
            RepoNotFoundOrPrivateError,
            404,
            "REPO_NOT_FOUND_OR_PRIVATE",
        ),
        (
            "fatal: unable to access 'https://github.com/a/b.git/': Could not resolve host: github.com",
            RepoCloneFailedError,
            502,
            "REPO_CLONE_FAILED",
        ),
    ],
)
def test_clone_failure_modes_and_cleanup(
    tmp_path: Path,
    stderr_text: str,
    expected_exc: type[Exception],
    expected_status: int,
    expected_code: str,
) -> None:
    created_temp_dirs: list[Path] = []

    def fake_mkdtemp(prefix: str = "") -> str:
        d = tmp_path / f"{prefix}fail"
        d.mkdir(parents=True, exist_ok=True)
        created_temp_dirs.append(d)
        return str(d)

    def failing_runner(cmd: list[str], **kwargs) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(args=cmd, returncode=128, stdout="", stderr=stderr_text)

    with patch("app.services.ingestion.repo_ingestor.tempfile.mkdtemp", side_effect=fake_mkdtemp):
        with pytest.raises(expected_exc) as exc_info:
            ingest_github_repository(
                "https://github.com/example-org/missing-repo",
                runner=failing_runner,
            )

    assert exc_info.value.status_code == expected_status  # type: ignore[attr-defined]
    assert exc_info.value.code == expected_code  # type: ignore[attr-defined]
    assert created_temp_dirs and not created_temp_dirs[0].exists()


def test_ignored_folders_binaries_lockfiles_and_oversized_files_are_skipped(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    _create_file(repo / "src" / "service.py", "def run():\n    return True\n")
    _create_file(repo / ".git" / "config", "[core]\n")
    _create_file(repo / "node_modules" / "pkg" / "index.js", "module.exports = 1;\n")
    _create_file(repo / "vendor" / "lib.py", "x = 1\n")
    _create_file(repo / "dist" / "app.js", "console.log(1);\n")
    _create_file(repo / "build" / "out.py", "y = 2\n")
    _create_file(repo / ".venv" / "lib.py", "z = 3\n")
    _create_file(repo / "venv" / "lib.py", "w = 4\n")
    _create_file(repo / "__pycache__" / "service.cpython-315.pyc", b"\x00\x01\x02")
    _create_file(repo / "package-lock.json", "{}")
    _create_file(repo / "poetry.lock", "[[package]]")
    _create_file(repo / "assets" / "logo.png", b"\x89PNG\r\n\x1a\n")
    _create_file(repo / "assets" / "bundle.min.js", "var a=1;")
    _create_file(repo / "data" / "null_bytes.txt", b"abc\x00def")
    _create_file(repo / "src" / "too_big.py", "a" * 500)

    result = scan_repository_directory(
        repo,
        repo_url="https://github.com/example-org/filtered",
        limits=IngestionLimits(max_file_bytes=100),
    )

    assert [f.relative_path for f in result.files] == ["src/service.py"]
    assert result.skipped_oversized_count == 1
    assert result.skipped_files_count >= 5
    assert any("exceeding 100 bytes" in w for w in result.warnings)


def test_max_file_count_and_max_total_bytes_raise_413(tmp_path: Path) -> None:
    repo = tmp_path / "repo_many"
    _create_file(repo / "a.py", "x = 1\n")
    _create_file(repo / "b.py", "x = 2\n")
    _create_file(repo / "c.py", "x = 3\n")

    with pytest.raises(RepoTooLargeError) as count_exc:
        scan_repository_directory(
            repo,
            repo_url="https://github.com/example-org/many",
            limits=IngestionLimits(max_file_count=2),
        )
    assert count_exc.value.status_code == 413
    assert count_exc.value.code == "REPO_TOO_LARGE"

    with pytest.raises(RepoTooLargeError) as size_exc:
        scan_repository_directory(
            repo,
            repo_url="https://github.com/example-org/heavy",
            limits=IngestionLimits(max_file_count=50, max_total_bytes=10),
        )
    assert size_exc.value.status_code == 413
    assert size_exc.value.code == "REPO_TOO_LARGE"


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "",
        "../secret.txt",
        "src/../../etc/passwd",
        "/etc/passwd",
        "\\Windows\\System32\\drivers\\etc\\hosts",
        "C:secret.txt",
        "src/./file.py",
        "src/\x00file.py",
    ],
)
def test_path_traversal_and_unsafe_paths_are_rejected(tmp_path: Path, unsafe_path: str) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    with pytest.raises(IngestionSecurityError):
        resolve_safe_repo_path(repo, unsafe_path)


def test_symlink_escape_is_rejected_during_path_resolution_and_scan(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    outside = tmp_path / "outside_secret.txt"
    outside.write_text("TOP_SECRET", encoding="utf-8")

    escape_link = repo / "leak.py"

    # Attempt native symlink; if Windows unprivileged shell blocks symlinks, mock cleanly.
    symlink_created = False
    try:
        escape_link.symlink_to(outside)
        symlink_created = True
    except OSError:
        _create_file(escape_link, "placeholder")

    if symlink_created:
        with pytest.raises(IngestionSecurityError):
            resolve_safe_repo_path(repo, "leak.py")
        with pytest.raises(IngestionSecurityError):
            scan_repository_directory(repo, repo_url="https://github.com/example-org/sym")
    else:
        real_is_symlink = Path.is_symlink
        real_resolve = Path.resolve

        def fake_is_symlink(self: Path) -> bool:
            if self.name == "leak.py":
                return True
            return real_is_symlink(self)

        def fake_resolve(self: Path, strict: bool = False) -> Path:
            if self.name == "leak.py":
                return real_resolve(outside)
            return real_resolve(self, strict=strict)

        with (
            patch.object(Path, "is_symlink", fake_is_symlink),
            patch.object(Path, "resolve", fake_resolve),
        ):
            with pytest.raises(IngestionSecurityError):
                resolve_safe_repo_path(repo, "leak.py")
            with pytest.raises(IngestionSecurityError):
                scan_repository_directory(repo, repo_url="https://github.com/example-org/sym")


def _build_zip_bytes(entries: list[tuple[str, bytes | str, int | None]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data, mode in entries:
            info = zipfile.ZipInfo(name)
            if mode is not None:
                info.external_attr = (mode & 0xFFFF) << 16
            raw = data.encode("utf-8") if isinstance(data, str) else data
            zf.writestr(info, raw)
    return buf.getvalue()


def test_zipball_fallback_when_git_missing_extracts_filtered_repo_and_cleans_up(
    tmp_path: Path,
) -> None:
    created_temp_dirs: list[Path] = []

    def fake_mkdtemp(prefix: str = "") -> str:
        d = tmp_path / f"{prefix}zip"
        d.mkdir(parents=True, exist_ok=True)
        created_temp_dirs.append(d)
        return str(d)

    zip_bytes = _build_zip_bytes(
        [
            ("owner-demo-abc123/app/main.py", "def run():\n    return 1\n", None),
            ("owner-demo-abc123/node_modules/pkg/index.js", "module.exports = {};", None),
            ("owner-demo-abc123/package-lock.json", "{}", None),
        ]
    )

    transport = httpx.MockTransport(lambda _req: httpx.Response(200, content=zip_bytes))
    client_factory = lambda **kwargs: httpx.Client(transport=transport, **kwargs)

    def missing_git_runner(*_args, **_kwargs):
        raise FileNotFoundError("git not found")

    with patch("app.services.ingestion.repo_ingestor.tempfile.mkdtemp", side_effect=fake_mkdtemp):
        result = ingest_github_repository(
            "https://github.com/example-org/demo-zip",
            runner=missing_git_runner,
            http_client_factory=client_factory,
        )

    assert [f.relative_path for f in result.files] == ["app/main.py"]
    assert created_temp_dirs and not created_temp_dirs[0].exists()


def test_zipball_fallback_rejects_traversal_symlinks_and_private_repos(tmp_path: Path) -> None:
    def missing_git_runner(*_args, **_kwargs):
        raise FileNotFoundError("git not found")

    # 1. 404 -> RepoNotFoundOrPrivateError
    t_404 = httpx.MockTransport(lambda _req: httpx.Response(404))
    with pytest.raises(RepoNotFoundOrPrivateError):
        ingest_github_repository(
            "https://github.com/example-org/private",
            runner=missing_git_runner,
            http_client_factory=lambda **kw: httpx.Client(transport=t_404, **kw),
        )

    # 2. Traversal entry -> IngestionSecurityError
    traversal_zip = _build_zip_bytes([("../escape.py", "x = 1", None)])
    t_trav = httpx.MockTransport(lambda _req: httpx.Response(200, content=traversal_zip))
    with pytest.raises(IngestionSecurityError):
        ingest_github_repository(
            "https://github.com/example-org/trav",
            runner=missing_git_runner,
            http_client_factory=lambda **kw: httpx.Client(transport=t_trav, **kw),
        )

    # 3. Symlink entry -> IngestionSecurityError
    symlink_zip = _build_zip_bytes([("owner-demo/link.py", "/etc/passwd", 0o120777)])
    t_sym = httpx.MockTransport(lambda _req: httpx.Response(200, content=symlink_zip))
    with pytest.raises(IngestionSecurityError):
        ingest_github_repository(
            "https://github.com/example-org/sym",
            runner=missing_git_runner,
            http_client_factory=lambda **kw: httpx.Client(transport=t_sym, **kw),
        )

