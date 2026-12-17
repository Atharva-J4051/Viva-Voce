"""SQLite persistence store for Round 2 exam sessions (Section 2 & 11)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path

from app.services.blob_client import VercelBlobJsonClient
from app.services.exam.models import ExamSessionRecord


class SQLiteExamStore:
    """Thread-safe SQLite store persisting ExamSessionRecord JSON snapshots, mirrored to Vercel Blob when configured."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        is_default_path = db_path is None or str(db_path).strip() == ""
        if is_default_path:
            resolved = Path(tempfile.gettempdir()) / "vivavoce_exam.db"
        else:
            resolved = Path(db_path)
        self._blob = VercelBlobJsonClient(
            "vivavoce_exams",
            enabled=None if is_default_path else False,
        )
        self._db_target = str(resolved)
        if self._db_target != ":memory:":
            resolved.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self._db_target, check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS exams (
                exam_id TEXT PRIMARY KEY,
                state TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                payload TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def _save_sqlite(self, exam: ExamSessionRecord, payload: str) -> None:
        self._conn.execute(
            """
            INSERT INTO exams (exam_id, state, updated_at, payload)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(exam_id) DO UPDATE SET
                state = excluded.state,
                updated_at = excluded.updated_at,
                payload = excluded.payload
            """,
            (exam.id, exam.state.value, exam.updated_at.isoformat(), payload),
        )
        self._conn.commit()

    def save(self, exam: ExamSessionRecord) -> None:
        payload = exam.model_dump_json()
        self._blob.put_json(exam.id, payload)
        self._save_sqlite(exam, payload)

    def get(self, exam_id: str) -> ExamSessionRecord | None:
        cur = self._conn.execute(
            "SELECT payload FROM exams WHERE exam_id = ?",
            (exam_id,),
        )
        row = cur.fetchone()
        local_exam = ExamSessionRecord.model_validate(json.loads(row[0])) if row is not None else None
        blob_raw = self._blob.get_json(exam_id)
        if blob_raw is not None:
            blob_exam = ExamSessionRecord.model_validate(blob_raw)
            if local_exam is None or blob_exam.updated_at >= local_exam.updated_at:
                self._save_sqlite(blob_exam, blob_exam.model_dump_json())
                return blob_exam
        return local_exam

    def list_recent(self, limit: int = 25) -> list[ExamSessionRecord]:
        cur = self._conn.execute(
            "SELECT payload FROM exams ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        )
        by_id: dict[str, ExamSessionRecord] = {}
        for row in cur.fetchall():
            rec = ExamSessionRecord.model_validate(json.loads(row[0]))
            by_id[rec.id] = rec
        for item_id in self._blob.list_keys(limit=limit):
            rec = self.get(item_id)
            if rec is not None:
                prev = by_id.get(rec.id)
                if prev is None or rec.updated_at >= prev.updated_at:
                    by_id[rec.id] = rec
        return sorted(by_id.values(), key=lambda r: r.updated_at, reverse=True)[:limit]
