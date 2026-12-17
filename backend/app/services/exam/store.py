"""SQLite persistence store for Round 2 exam sessions (Section 2 & 11)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
from pathlib import Path

from app.services.exam.models import ExamSessionRecord


class SQLiteExamStore:
    """Thread-safe SQLite store persisting ExamSessionRecord JSON snapshots."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        if db_path is None or str(db_path).strip() == "":
            resolved = Path(tempfile.gettempdir()) / "vivavoce_exam.db"
        else:
            resolved = Path(db_path)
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

    def save(self, exam: ExamSessionRecord) -> None:
        payload = exam.model_dump_json()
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

    def get(self, exam_id: str) -> ExamSessionRecord | None:
        cur = self._conn.execute(
            "SELECT payload FROM exams WHERE exam_id = ?",
            (exam_id,),
        )
        row = cur.fetchone()
        if row is None:
            return None
        return ExamSessionRecord.model_validate(json.loads(row[0]))

    def list_recent(self, limit: int = 25) -> list[ExamSessionRecord]:
        cur = self._conn.execute(
            "SELECT payload FROM exams ORDER BY updated_at DESC LIMIT ?",
            (limit,),
        )
        return [ExamSessionRecord.model_validate(json.loads(row[0])) for row in cur.fetchall()]
