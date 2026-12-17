"""File-backed session store for warm serverless and multi-worker persistence."""

from __future__ import annotations

import json
import logging
import os
import re
import tempfile
from pathlib import Path

from pydantic import BaseModel

from app.services.viva.models import RepoAnalysisOutput, VivaSession

logger = logging.getLogger(__name__)

_SAFE_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def _session_progress_key(session: VivaSession) -> tuple[int, int, int, int]:
    """Monotonic comparison key so stale reads never roll back session progression."""
    turn_steps = sum(1 + (1 if turn.followup_answer else 0) for turn in session.transcript)
    followup_pending = 1 if session.pending_followup is not None else 0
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

    def _blob_uncached_target(self, pathname: str) -> str:
        """Build a `?cache=0` delivery URL for immediate read-after-write consistency."""
        try:
            from vercel.blob._internal.credentials import store_from_read_write_token
            from vercel.blob._internal.validation import (
                construct_delivery_url,
                normalize_store_id,
            )

            raw_store = os.environ.get("BLOB_STORE_ID", "").strip()
            store_id: str | None = normalize_store_id(raw_store) if raw_store else None
            if store_id is None:
                token = (
                    os.environ.get("BLOB_READ_WRITE_TOKEN")
                    or os.environ.get("VERCEL_BLOB_READ_WRITE_TOKEN")
                    or ""
                ).strip()
                if token.startswith("vercel_blob_rw_"):
                    store_id = store_from_read_write_token(token)
            if store_id:
                return f"{construct_delivery_url(store_id, pathname, 'private')}?cache=0"
        except Exception:
            pass
        return pathname

    def _save_to_blob(self, session_id: str, payload: str) -> None:
        if not self._use_blob:
            return
        pathname = self._blob_pathname(session_id)
        if pathname is None:
            return
        try:
            from vercel.blob import sync as vercel_blob

            vercel_blob.put_blob(
                pathname,
                payload.encode("utf-8"),
                access="private",
                content_type="application/json",
                add_random_suffix=False,
                allow_overwrite=True,
                cache_control_max_age=0,
            )
        except Exception as exc:
            logger.warning("Vercel Blob write skipped (%s)", type(exc).__name__)

    def _load_from_blob(self, session_id: str) -> _StoredSessionBundle | None:
        if not self._use_blob:
            return None
        pathname = self._blob_pathname(session_id)
        if pathname is None:
            return None
        try:
            from vercel.blob import sync as vercel_blob

            target = self._blob_uncached_target(pathname)
            res = vercel_blob.get_blob(target, access="private")
            raw = json.loads(res.body.decode("utf-8"))
            bundle = _StoredSessionBundle.model_validate(raw)
        except Exception as exc:
            if "BlobNotFoundError" not in type(exc).__name__:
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
