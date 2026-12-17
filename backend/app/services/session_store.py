"""File-backed session store for warm serverless and multi-worker persistence."""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import quote

import httpx
from pydantic import BaseModel

from app.services.viva.models import RepoAnalysisOutput, VivaSession

logger = logging.getLogger(__name__)

_SAFE_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_BLOB_API_VERSION = "12"
_BLOB_API_BASE = "https://vercel.com/api/blob"
_BLOB_TIMEOUT_SECONDS = 10.0


def _session_progress_key(session: VivaSession) -> tuple[int, int, int, int]:
    """Monotonic comparison key so stale reads never roll back session progression."""
    turn_steps = sum(
        (1 if turn.main_answer is not None else 0)
        + (1 if turn.followup_answer is not None else 0)
        for turn in session.turns
    )
    followup_pending = (
        1
        if any(
            turn.followup is not None and turn.followup_answer is None
            for turn in session.turns
        )
        else 0
    )
    terminal = 1 if session.status.value in {"ready_for_report", "completed"} else 0
    return (terminal, turn_steps, session.current_question_index, followup_pending)


class _StoredSessionBundle(BaseModel):
    session: VivaSession
    analysis: RepoAnalysisOutput | None = None


class FileBackedSessionStore:
    """In-memory + `/tmp` JSON session store, backed by private Vercel Blob when configured."""

    def __init__(
        self,
        base_dir: Path | None = None,
        *,
        use_blob: bool | None = None,
    ) -> None:
        self._base_dir = base_dir or (Path(tempfile.gettempdir()) / "vivavoce_sessions")
        if use_blob is None:
            self._use_blob = base_dir is None and bool(
                os.environ.get("BLOB_READ_WRITE_TOKEN", "").strip()
            )
        else:
            self._use_blob = use_blob
        self._sessions: dict[str, VivaSession] = {}
        self._analyses: dict[str, RepoAnalysisOutput] = {}

    def _session_file(self, session_id: str) -> Path | None:
        if not _SAFE_SESSION_ID_RE.match(session_id):
            return None
        return self._base_dir / f"{session_id}.json"

    def _blob_pathname(self, session_id: str) -> str | None:
        if not _SAFE_SESSION_ID_RE.match(session_id):
            return None
        return f"vivavoce_sessions/{session_id}.json"

    def _blob_token(self) -> str:
        return (
            os.environ.get("BLOB_READ_WRITE_TOKEN")
            or os.environ.get("VERCEL_BLOB_READ_WRITE_TOKEN")
            or ""
        ).strip()

    def _blob_store_id(self, token: str) -> str | None:
        raw_store = os.environ.get("BLOB_STORE_ID", "").strip()
        if raw_store:
            cleaned = raw_store.removeprefix("store_").lower()
            return cleaned or None
        parts = token.split("_")
        # Format: vercel_blob_rw_<STORE_ID>_<SECRET>
        if len(parts) >= 5 and parts[0] == "vercel" and parts[1] == "blob" and parts[2] == "rw":
            return parts[3].lower() or None
        return None

    def _blob_uncached_target(self, pathname: str) -> str:
        """Build a `?cache=0` delivery URL for immediate read-after-write consistency."""
        token = self._blob_token()
        store_id = self._blob_store_id(token)
        if store_id:
            quoted_path = quote(pathname.lstrip("/"), safe="/")
            return f"https://{store_id}.private.blob.vercel-storage.com/{quoted_path}?cache=0"
        return pathname

    def _save_to_blob(self, session_id: str, payload: str) -> None:
        if not self._use_blob:
            return
        pathname = self._blob_pathname(session_id)
        token = self._blob_token()
        if pathname is None or not token:
            return
        api_base = (
            os.environ.get("VERCEL_BLOB_API_URL")
            or os.environ.get("NEXT_PUBLIC_VERCEL_BLOB_API_URL")
            or _BLOB_API_BASE
        ).rstrip("/")
        try:
            with httpx.Client(timeout=_BLOB_TIMEOUT_SECONDS) as client:
                response = client.put(
                    api_base,
                    params={"pathname": pathname},
                    content=payload.encode("utf-8"),
                    headers={
                        "authorization": f"Bearer {token}",
                        "x-api-version": _BLOB_API_VERSION,
                        "x-vercel-blob-access": "private",
                        "x-add-random-suffix": "0",
                        "x-allow-overwrite": "1",
                        "x-cache-control-max-age": "0",
                        "x-content-type": "application/json",
                    },
                )
                response.raise_for_status()
        except Exception as exc:
            logger.warning("Vercel Blob write skipped (%s)", type(exc).__name__)

    def _load_from_blob(self, session_id: str) -> _StoredSessionBundle | None:
        if not self._use_blob:
            return None
        pathname = self._blob_pathname(session_id)
        token = self._blob_token()
        if pathname is None or not token:
            return None
        target = self._blob_uncached_target(pathname)
        if not target.startswith("https://"):
            return None
        try:
            with httpx.Client(timeout=_BLOB_TIMEOUT_SECONDS) as client:
                response = client.get(
                    target,
                    headers={
                        "authorization": f"Bearer {token}",
                        "x-api-version": _BLOB_API_VERSION,
                    },
                )
                if response.status_code == 404:
                    return None
                response.raise_for_status()
                bundle = _StoredSessionBundle.model_validate(response.json())
        except Exception as exc:
            logger.warning("Vercel Blob read failed (%s)", type(exc).__name__)
            return None
        existing = self._sessions.get(session_id)
        if existing is not None and _session_progress_key(existing) > _session_progress_key(bundle.session):
            return _StoredSessionBundle(
                session=existing,
                analysis=self._analyses.get(session_id) or bundle.analysis,
            )
        self._sessions[session_id] = bundle.session
        if bundle.analysis is not None:
            self._analyses[session_id] = bundle.analysis
        return bundle

    def save(self, session: VivaSession, analysis: RepoAnalysisOutput | None = None) -> None:
        self._sessions[session.session_id] = session
        if analysis is not None:
            self._analyses[session.session_id] = analysis
        existing_analysis = self._analyses.get(session.session_id)
        bundle = _StoredSessionBundle(session=session, analysis=existing_analysis)
        payload = bundle.model_dump_json()

        self._save_to_blob(session.session_id, payload)

        target = self._session_file(session.session_id)
        if target is None:
            return
        try:
            self._base_dir.mkdir(parents=True, exist_ok=True)
            tmp_path = target.with_suffix(".json.tmp")
            tmp_path.write_text(payload, encoding="utf-8")
            tmp_path.replace(target)
        except OSError as exc:
            logger.warning("Session file write skipped (%s)", type(exc).__name__)

    def _load_from_disk(self, session_id: str) -> _StoredSessionBundle | None:
        target = self._session_file(session_id)
        if target is None or not target.is_file():
            return None
        try:
            raw = json.loads(target.read_text(encoding="utf-8"))
            bundle = _StoredSessionBundle.model_validate(raw)
        except Exception as exc:
            logger.warning("Failed loading session file (%s)", type(exc).__name__)
            return None
        existing = self._sessions.get(session_id)
        if existing is not None and _session_progress_key(existing) > _session_progress_key(bundle.session):
            return _StoredSessionBundle(
                session=existing,
                analysis=self._analyses.get(session_id) or bundle.analysis,
            )
        self._sessions[session_id] = bundle.session
        if bundle.analysis is not None:
            self._analyses[session_id] = bundle.analysis
        return bundle

    def get(self, session_id: str) -> VivaSession | None:
        if self._use_blob:
            blob_bundle = self._load_from_blob(session_id)
            if blob_bundle is not None:
                return blob_bundle.session
        cached = self._sessions.get(session_id)
        if cached is not None:
            return cached
        loaded = self._load_from_disk(session_id)
        return loaded.session if loaded is not None else None

    def get_analysis(self, session_id: str) -> RepoAnalysisOutput | None:
        if self._use_blob:
            blob_bundle = self._load_from_blob(session_id)
            if blob_bundle is not None:
                return blob_bundle.analysis
        cached = self._analyses.get(session_id)
        if cached is not None:
            return cached
        loaded = self._load_from_disk(session_id)
        return loaded.analysis if loaded is not None else None
