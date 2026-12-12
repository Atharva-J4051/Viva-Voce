"""File-backed session store for warm serverless and multi-worker persistence."""

from __future__ import annotations

import json
import logging
import re
import tempfile
from pathlib import Path

from pydantic import BaseModel

from app.services.viva.models import RepoAnalysisOutput, VivaSession

logger = logging.getLogger(__name__)

_SAFE_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class _StoredSessionBundle(BaseModel):
    session: VivaSession
    analysis: RepoAnalysisOutput | None = None


class FileBackedSessionStore:
    """In-memory + `/tmp` JSON session store requiring no external database."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self._base_dir = base_dir or (Path(tempfile.gettempdir()) / "vivavoce_sessions")
        self._sessions: dict[str, VivaSession] = {}
        self._analyses: dict[str, RepoAnalysisOutput] = {}

    def _session_file(self, session_id: str) -> Path | None:
        if not _SAFE_SESSION_ID_RE.match(session_id):
            return None
        return self._base_dir / f"{session_id}.json"

    def save(self, session: VivaSession, analysis: RepoAnalysisOutput | None = None) -> None:
        self._sessions[session.session_id] = session
        if analysis is not None:
            self._analyses[session.session_id] = analysis
        existing_analysis = self._analyses.get(session.session_id)

        target = self._session_file(session.session_id)
        if target is None:
            return
        try:
            self._base_dir.mkdir(parents=True, exist_ok=True)
            bundle = _StoredSessionBundle(session=session, analysis=existing_analysis)
            tmp_path = target.with_suffix(".json.tmp")
            tmp_path.write_text(bundle.model_dump_json(), encoding="utf-8")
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
        self._sessions[session_id] = bundle.session
        if bundle.analysis is not None:
            self._analyses[session_id] = bundle.analysis
        return bundle

    def get(self, session_id: str) -> VivaSession | None:
        cached = self._sessions.get(session_id)
        if cached is not None:
            return cached
        loaded = self._load_from_disk(session_id)
        return loaded.session if loaded is not None else None

    def get_analysis(self, session_id: str) -> RepoAnalysisOutput | None:
        cached = self._analyses.get(session_id)
        if cached is not None:
            return cached
        loaded = self._load_from_disk(session_id)
        return loaded.analysis if loaded is not None else None
