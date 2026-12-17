"""End-to-end API tests for Round 2 Exam (student), Integrity Guard, Audio, and Judge Console."""

from __future__ import annotations

import sys
from pathlib import Path

from fastapi.testclient import TestClient

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.config import Settings
from app.main import create_app
from app.services.exam.exam_engine import ExamService
from app.services.exam.store import SQLiteExamStore
from app.services.exam.transcription import TranscriptionResult
from app.services.ingestion.repo_ingestor import IngestedFile, IngestedRepository


class StubTranscriber:
    def __init__(self, text: str, stt_quality: str = "clear") -> None:
        self.text = text
        self.stt_quality = stt_quality

    def transcribe(self, *, audio_bytes: bytes, filename: str, content_type: str, vocab_words):
        return TranscriptionResult(
            raw_text=self.text,
            stt_quality=self.stt_quality,
            avg_logprob=-0.2 if self.stt_quality == "clear" else -1.3,
            no_speech_prob=0.05 if self.stt_quality == "clear" else 0.8,
        )


def _second_python_repo(repo_url: str = "https://github.com/example/inventory") -> IngestedRepository:
    files = [
        IngestedFile(
            relative_path=f"inv/mod_{i}.py",
            size_bytes=200,
            line_count=8,
            content=(
                f"def validate_stock_{i}(qty, stock=5):\n"
                f"    if qty <= 0:\n"
                f"        raise ValueError('invalid qty')\n"
                f"    if qty > stock:\n"
                f"        return reserve_backorder_{i}(qty)\n"
                f"    return qty\n"
            ),
        )
        for i in range(1, 5)
    ]
    return IngestedRepository(repo_url=repo_url, default_branch="main", files=files)


def test_student_endpoints_never_leak_keys_or_scores_and_gate_blocks_round2(tmp_path: Path) -> None:
    db_path = tmp_path / "exam_gate.db"
    service = ExamService(store=SQLiteExamStore(db_path))
    app = create_app(
        settings=Settings(judge_pin="9999"),
        repo_ingestor=_second_python_repo,
        exam_service=service,
    )
    client = TestClient(app)

    # Create rehearsed demo exam
    demo_resp = client.post("/api/v1/exams/demo-rehearsed", json={"student_name": "Asha"})
    assert demo_resp.status_code == 201
    demo_body = demo_resp.json()
    exam_id = demo_body["exam_id"]
    assert demo_body["is_rehearsed_demo"] is True
    assert demo_body["facts_extracted_count"] > 0

    # Student payload must NEVER contain key_points, good_answer, claims, or scores
    raw_dump = str(demo_body)
    assert "key_points" not in raw_dump
    assert "good_answer" not in raw_dump
    assert "ai_total" not in raw_dump

    # Consent & fullscreen required
    bad_consent = client.post(
        f"/api/v1/exams/{exam_id}/consent",
        json={"consent_accepted": True, "fullscreen_entered": False, "mic_tested": True, "tab_id": "tab-1"},
    )
    assert bad_consent.status_code == 400

    # Enter Round 1
    r1_start = client.post(
        f"/api/v1/exams/{exam_id}/consent",
        json={"consent_accepted": True, "fullscreen_entered": True, "mic_tested": True, "tab_id": "tab-1"},
    )
    assert r1_start.status_code == 200
    r1_data = r1_start.json()
    assert r1_data["state"] == "round1"
    q1 = r1_data["active_question"]
    assert q1 is not None
    assert "key_points" not in q1
    assert "good_answer" not in q1

    # Round 2 blocked before passing Round 1
    blocked_r2 = client.post(f"/api/v1/exams/{exam_id}/enter-round2", json={"tab_id": "tab-1"})
    assert blocked_r2.status_code == 403
    assert blocked_r2.json()["error"]["code"] == "ROUND2_LOCKED"

    # Second tab refused
    second_tab = client.get(f"/api/v1/exams/{exam_id}", params={"tab_id": "tab-2"})
    assert second_tab.status_code == 409
    assert second_tab.json()["error"]["code"] == "SESSION_ACTIVE_IN_ANOTHER_TAB"


def test_integrity_thresholds_reload_persistence_and_judge_override_flow(tmp_path: Path) -> None:
    db_path = tmp_path / "exam_full.db"
    service = ExamService(
        store=SQLiteExamStore(db_path),
        transcriber=StubTranscriber("It raises ValueError when cart is empty and calls apply discount."),
    )
    app = create_app(
        settings=Settings(judge_pin="4321"),
        repo_ingestor=_second_python_repo,
        exam_service=service,
    )
    client = TestClient(app)

    demo = client.post("/api/v1/exams/demo-rehearsed", json={"student_name": "Riya"}).json()
    exam_id = demo["exam_id"]

    start = client.post(
        f"/api/v1/exams/{exam_id}/consent",
        json={"consent_accepted": True, "fullscreen_entered": True, "mic_tested": True, "tab_id": "tab-a"},
    ).json()
    q_id = start["active_question"]["question_id"]

    # 1st & 2nd leave -> warning; 3rd leave -> flagged; 5th leave -> paused!
    for i in range(1, 6):
        inc = client.post(
            f"/api/v1/exams/{exam_id}/incidents",
            json={"type": "tab_switch", "duration_seconds": 3, "tab_id": "tab-a"},
        ).json()
        if i in (1, 2):
            assert "You left the exam" in inc["integrity_warning"]
            assert inc["paused"] is False
        elif i in (3, 4):
            assert "flagged" in inc["integrity_warning"].lower()
        else:
            assert inc["paused"] is True

    # Reload persistence: fresh ExamService pointing to same SQLite DB keeps count & paused state
    reloaded_service = ExamService(store=SQLiteExamStore(db_path))
    reloaded_view = reloaded_service.to_student_view(reloaded_service.get_exam(exam_id))
    assert reloaded_view["leave_count"] == 5
    assert reloaded_view["paused"] is True

    # Submitting while paused fails with 409
    paused_ans = client.post(
        f"/api/v1/exams/{exam_id}/answers",
        json={"question_id": q_id, "answer_text": "Checks cart and applies discount.", "tab_id": "tab-a"},
    )
    assert paused_ans.status_code == 409

    # Judge auth check
    assert client.get(f"/api/v1/judge/exams/{exam_id}").status_code == 401
    assert client.get(f"/api/v1/judge/exams/{exam_id}", headers={"X-Judge-Pin": "0000"}).status_code == 401

    judge_headers = {"X-Judge-Pin": "4321"}
    j_view = client.get(f"/api/v1/judge/exams/{exam_id}", headers=judge_headers).json()
    assert j_view["integrity"]["flagged"] is True
    assert j_view["integrity"]["paused"] is True

    # Judge unpauses
    client.post(
        f"/api/v1/judge/exams/{exam_id}/unpause",
        headers=judge_headers,
        json={"reason": "Confirmed network glitch"},
    )

    # Request hint -> accepted hint deducts 0.5
    hint_res = client.post(
        f"/api/v1/exams/{exam_id}/hint",
        json={"question_id": q_id, "tab_id": "tab-a"},
    )
    assert hint_res.status_code == 200
    assert hint_res.json()["hints_used"] == 1

    # Audio upload -> returns correction suggestion for `apply discount` -> `apply_discount`
    audio_resp = client.post(
        f"/api/v1/exams/{exam_id}/audio",
        data={"question_id": q_id, "tab_id": "tab-a"},
        files={"file": ("answer.webm", b"FAKE_WEBM_BYTES", "audio/webm")},
    )
    assert audio_resp.status_code == 200
    audio_body = audio_resp.json()["audio_answer"]
    answer_id = audio_body["answer_id"]
    corr_ids = [c["suggestion_id"] for c in audio_body["corrections"]]

    corr_resp = client.post(
        f"/api/v1/exams/{exam_id}/answers/{answer_id}/corrections",
        json={"accepted_suggestion_ids": corr_ids, "tab_id": "tab-a"},
    )
    assert corr_resp.status_code == 200

    # Judge overrides score (requires reason, preserves both ai_total & judge_total)
    bad_override = client.post(
        f"/api/v1/judge/exams/{exam_id}/override",
        headers=judge_headers,
        json={"answer_id": answer_id, "judge_total": 8.0, "judge_reason": "   "},
    )
    assert bad_override.status_code == 422

    ok_override = client.post(
        f"/api/v1/judge/exams/{exam_id}/override",
        headers=judge_headers,
        json={"answer_id": answer_id, "judge_total": 8.5, "judge_reason": "Student explained logic clearly."},
    )
    assert ok_override.status_code == 200
    scored_ans = ok_override.json()["answers"][0]
    assert scored_ans["score"]["judge_total"] == 8.5
    assert scored_ans["score"]["judge_reason"] == "Student explained logic clearly."

    # Judge unlocks Round 2 (requires reason), student enters Round 2, judge finalizes
    client.post(
        f"/api/v1/judge/exams/{exam_id}/unlock-round2",
        headers=judge_headers,
        json={"reason": "Demo Round 2 unlock"},
    )
    r2 = client.post(f"/api/v1/exams/{exam_id}/enter-round2", json={"tab_id": "tab-a"})
    assert r2.status_code == 200
    assert r2.json()["state"] == "round2"

    # Student cannot view final report before finalize
    assert client.get(f"/api/v1/exams/{exam_id}/report").status_code == 409

    # Finalize and check report rules
    final_rep = client.post(f"/api/v1/judge/exams/{exam_id}/finalize", headers=judge_headers).json()
    assert final_rep["integrity_heading"] == "Context, not proof"
    assert final_rep["disclaimer"] == "This report checks comprehension. It does not prove who wrote the code."
    assert "hotspots examined" in final_rep["coverage_summary"]
    assert client.get(f"/api/v1/exams/{exam_id}/report").status_code == 200
