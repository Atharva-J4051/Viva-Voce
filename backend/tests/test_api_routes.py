"""FastAPI HTTP integration tests aligned with docs/API_CONTRACT.md."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.config import Settings
from app.main import create_app
from app.services.ingestion.errors import (
    IngestionTimeoutError,
    RepoNotFoundOrPrivateError,
    RepoTooLargeError,
)
from app.services.ingestion.repo_ingestor import IngestedFile, IngestedRepository
from app.services.session_store import FileBackedSessionStore
from app.services.viva.models import AnswerType, AssessmentLabel
from app.services.viva.session_engine import VivaSessionEngine


def _sample_ingested_repo(
    repo_url: str = "https://github.com/example-team/sample-app",
    *,
    num_python_files: int = 3,
) -> IngestedRepository:
    files = [
        IngestedFile(
            relative_path=f"app/mod_{i}.py",
            size_bytes=80,
            line_count=4,
            content=(
                f"def handler_{i}(value: int) -> int:\n"
                f"    if value < 0:\n"
                f"        raise ValueError('negative')\n"
                f"    return value + {i}\n"
            ),
        )
        for i in range(1, num_python_files + 1)
    ]
    return IngestedRepository(
        repo_url=repo_url,
        default_branch="main",
        files=files,
        skipped_files_count=1,
        skipped_oversized_count=0,
        warnings=[],
    )


def test_health_and_cors_configuration() -> None:
    app = create_app(settings=Settings(frontend_origin="http://localhost:3000"))
    client = TestClient(app)

    r1 = client.get("/health")
    r2 = client.get("/api/v1/health")
    assert r1.status_code == 200
    assert r1.json() == {"status": "ok"}
    assert r2.status_code == 200
    assert r2.json() == {"status": "ok"}

    allowed_preflight = client.options(
        "/api/v1/sessions",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert allowed_preflight.headers.get("access-control-allow-origin") == "http://localhost:3000"

    blocked_preflight = client.options(
        "/api/v1/sessions",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert "access-control-allow-origin" not in blocked_preflight.headers


def test_create_session_error_envelopes() -> None:
    # 1. Invalid GitHub URL -> 400 INVALID_GITHUB_URL
    app_real_ingestor = create_app()
    client_real = TestClient(app_real_ingestor)
    bad_url_resp = client_real.post(
        "/api/v1/sessions",
        json={"github_url": "https://gitlab.com/user/repo"},
    )
    assert bad_url_resp.status_code == 400
    assert bad_url_resp.json()["error"]["code"] == "INVALID_GITHUB_URL"

    # 2. Private / Not found -> 404 REPO_NOT_FOUND_OR_PRIVATE
    def fail_private(_url: str) -> IngestedRepository:
        raise RepoNotFoundOrPrivateError()

    client_404 = TestClient(create_app(repo_ingestor=fail_private))
    r404 = client_404.post("/api/v1/sessions", json={"github_url": "https://github.com/a/b"})
    assert r404.status_code == 404
    assert r404.json()["error"]["code"] == "REPO_NOT_FOUND_OR_PRIVATE"

    # 3. Repo too large -> 413 REPO_TOO_LARGE
    def fail_large(_url: str) -> IngestedRepository:
        raise RepoTooLargeError("Too many files")

    client_413 = TestClient(create_app(repo_ingestor=fail_large))
    r413 = client_413.post("/api/v1/sessions", json={"github_url": "https://github.com/a/b"})
    assert r413.status_code == 413
    assert r413.json()["error"]["code"] == "REPO_TOO_LARGE"

    # 4. Clone timeout -> 504 INGESTION_OR_LLM_TIMEOUT
    def fail_timeout(_url: str) -> IngestedRepository:
        raise IngestionTimeoutError(45)

    client_504 = TestClient(create_app(repo_ingestor=fail_timeout))
    r504 = client_504.post("/api/v1/sessions", json={"github_url": "https://github.com/a/b"})
    assert r504.status_code == 504
    assert r504.json()["error"]["code"] == "INGESTION_OR_LLM_TIMEOUT"

    # 5. Insufficient evidence (0 Python files) -> 422 INSUFFICIENT_CODE_EVIDENCE
    client_empty = TestClient(
        create_app(repo_ingestor=lambda url: _sample_ingested_repo(url, num_python_files=0))
    )
    r422 = client_empty.post("/api/v1/sessions", json={"github_url": "https://github.com/a/b"})
    assert r422.status_code == 422
    assert r422.json()["error"]["code"] == "INSUFFICIENT_CODE_EVIDENCE"


def test_full_http_viva_lifecycle_with_mocked_ingestion() -> None:
    app = create_app(repo_ingestor=lambda url: _sample_ingested_repo(url, num_python_files=3))
    client = TestClient(app)

    # Start session
    create_resp = client.post(
        "/api/v1/sessions",
        json={"github_url": "https://github.com/example-team/sample-app"},
    )
    assert create_resp.status_code == 201
    created = create_resp.json()
    session_id = created["session_id"]
    assert created["status"] == "in_progress"
    assert created["total_questions"] == 3
    assert created["current_question_index"] == 0
    assert created["active_question"]["question_id"] == "q_1"
    assert "expected_concepts" not in created["active_question"]

    # Report before completion -> 409 REPORT_NOT_READY
    early_report = client.get(f"/api/v1/sessions/{session_id}/report")
    assert early_report.status_code == 409
    assert early_report.json()["error"]["code"] == "REPORT_NOT_READY"

    # Empty answer -> 422 VALIDATION_ERROR
    empty_ans = client.post(
        f"/api/v1/sessions/{session_id}/answers",
        json={
            "question_id": "q_1",
            "answer_type": "main",
            "answer_text": "   ",
            "input_mode": "typed",
        },
    )
    assert empty_ans.status_code == 422
    assert empty_ans.json()["error"]["code"] == "VALIDATION_ERROR"

    # Wrong question_id -> 409 INVALID_SESSION_STATE
    wrong_id = client.post(
        f"/api/v1/sessions/{session_id}/answers",
        json={
            "question_id": "q_2",
            "answer_type": "main",
            "answer_text": "Some explanation",
            "input_mode": "typed",
        },
    )
    assert wrong_id.status_code == 409
    assert wrong_id.json()["error"]["code"] == "INVALID_SESSION_STATE"

    # Answer all 3 questions (and any triggered follow-up) until completed
    current_q = created["active_question"]
    safety_counter = 0
    while current_q is not None and safety_counter < 10:
        safety_counter += 1
        answer_resp = client.post(
            f"/api/v1/sessions/{session_id}/answers",
            json={
                "question_id": current_q["question_id"],
                "answer_type": current_q["turn_type"],
                "answer_text": "It checks negative values, raises ValueError, and returns value plus offset.",
                "input_mode": "typed",
            },
        )
        assert answer_resp.status_code == 200
        body = answer_resp.json()
        assert body["last_evaluation"]["question_id"] == current_q["question_id"]
        assert body["last_evaluation"]["turn_type"] in {
            AnswerType.MAIN.value,
            AnswerType.FOLLOWUP.value,
        }
        assert body["last_evaluation"]["assessment_label"] in {
            item.value for item in AssessmentLabel
        }
        current_q = body["next_question"]

    # Fetch final session state -> completed, active_question is None
    state_resp = client.get(f"/api/v1/sessions/{session_id}")
    assert state_resp.status_code == 200
    assert state_resp.json()["status"] == "completed"
    assert state_resp.json()["active_question"] is None

    # Fetch final report -> 200 OK with 4 rubric dimensions
    report_resp = client.get(f"/api/v1/sessions/{session_id}/report")
    assert report_resp.status_code == 200
    report = report_resp.json()
    assert report["session_id"] == session_id
    assert len(report["rubric"]) == 4
    assert len(report["transcript"]) == 3
    assert report["human_review_note"]

    # Unknown session -> 404 SESSION_NOT_FOUND
    missing = client.get("/api/v1/sessions/does-not-exist")
    assert missing.status_code == 404
    assert missing.json()["error"]["code"] == "SESSION_NOT_FOUND"


def test_file_backed_session_store_persists_across_instances(tmp_path: Path) -> None:
    engine_1 = VivaSessionEngine(store=FileBackedSessionStore(base_dir=tmp_path))
    app_1 = create_app(
        repo_ingestor=lambda url: _sample_ingested_repo(url, num_python_files=3),
        session_engine=engine_1,
    )
    client_1 = TestClient(app_1)
    created = client_1.post(
        "/api/v1/sessions",
        json={"github_url": "https://github.com/example-team/sample-app"},
    ).json()
    session_id = created["session_id"]

    # New engine + store pointing to same directory should load persisted session seamlessly
    engine_2 = VivaSessionEngine(store=FileBackedSessionStore(base_dir=tmp_path))
    app_2 = create_app(session_engine=engine_2)
    client_2 = TestClient(app_2)
    fetched = client_2.get(f"/api/v1/sessions/{session_id}")
    assert fetched.status_code == 200
    assert fetched.json()["session_id"] == session_id
    assert fetched.json()["active_question"]["question_id"] == "q_1"


def test_file_backed_session_store_uses_uncached_private_blob_url(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("BLOB_READ_WRITE_TOKEN", "vercel_blob_rw_WMkJs0gXy3Agm6Un_dummysecret")
    monkeypatch.delenv("BLOB_STORE_ID", raising=False)
    store = FileBackedSessionStore()
    assert store._use_blob is True
    url = store._blob_uncached_target("vivavoce_sessions/sess-1.json")
    assert url == "https://wmkjs0gxy3agm6un.private.blob.vercel-storage.com/vivavoce_sessions/sess-1.json?cache=0"

    # Also verify _load_from_blob + _session_progress_key when session is already cached
    engine = VivaSessionEngine(store=FileBackedSessionStore(base_dir=tmp_path))
    app = create_app(
        repo_ingestor=lambda u: _sample_ingested_repo(u, num_python_files=3),
        session_engine=engine,
    )
    client = TestClient(app)
    created = client.post(
        "/api/v1/sessions",
        json={"github_url": "https://github.com/example-team/sample-app"},
    ).json()
    session_id = created["session_id"]
    session_obj = engine.get_session(session_id)

    blob_store = FileBackedSessionStore(use_blob=True)
    blob_store._sessions[session_id] = session_obj
    from app.services.session_store import _StoredSessionBundle, _session_progress_key

    assert _session_progress_key(session_obj) == (0, 0, 0, 0)
    payload = _StoredSessionBundle(session=session_obj).model_dump_json()

    class _FakeResp:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        def json(self) -> dict:
            import json
            return json.loads(payload)

    class _FakeClient:
        def __init__(self, *args, **kwargs) -> None:
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            pass

        def get(self, *args, **kwargs):
            return _FakeResp()

    monkeypatch.setattr("app.services.session_store.httpx.Client", _FakeClient)
    loaded = blob_store._load_from_blob(session_id)
    assert loaded is not None
    assert loaded.session.session_id == session_id

