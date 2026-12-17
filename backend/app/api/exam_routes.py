"""FastAPI routes for Round 2 Exam (student) and Judge Console (PIN-protected)."""

from __future__ import annotations

import hmac
from typing import Any

from fastapi import APIRouter, Depends, File, Form, Header, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field

from app.services.analyzer_interface import RepoAnalyzer
from app.services.exam.exam_engine import (
    ExamDomainError,
    ExamService,
    build_rehearsed_demo_ingested_repo,
)

router = APIRouter(tags=["exam"])


class _StrictReq(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class CreateExamRequest(_StrictReq):
    github_url: str = Field(..., min_length=1, max_length=500)
    student_name: str = Field(default="Student", min_length=1, max_length=120)
    pass_mark: float | None = Field(default=None, ge=0.0, le=10.0)
    total_time_seconds: int | None = Field(default=None, ge=120, le=3600)
    round_time_seconds: int | None = Field(default=None, ge=60, le=1800)


class CreateDemoExamRequest(_StrictReq):
    student_name: str = Field(default="Student", min_length=1, max_length=120)


class ConsentRequest(_StrictReq):
    consent_accepted: bool
    fullscreen_entered: bool
    fullscreen_supported: bool = True
    mic_tested: bool = False
    tab_id: str = Field(..., min_length=1, max_length=128)


class EnterRound2Request(_StrictReq):
    tab_id: str | None = None


class SubmitTypedAnswerRequest(_StrictReq):
    question_id: str = Field(..., min_length=1)
    answer_text: str = Field(..., min_length=1, max_length=8000)
    mode: str = Field(default="typed")
    tab_id: str | None = None


class ApplyCorrectionsRequest(_StrictReq):
    accepted_suggestion_ids: list[str] = Field(default_factory=list)
    tab_id: str | None = None


class RequestHintBody(_StrictReq):
    question_id: str = Field(..., min_length=1)
    tab_id: str | None = None


class IncidentRequest(_StrictReq):
    type: str = Field(..., min_length=1, max_length=64)
    duration_seconds: int = Field(default=0, ge=0, le=86400)
    detail: str = Field(default="", max_length=300)
    tab_id: str | None = None


class HeartbeatRequest(_StrictReq):
    tab_id: str = Field(..., min_length=1, max_length=128)
    live_caption: str | None = None


class JudgeAuthRequest(_StrictReq):
    pin: str = Field(..., min_length=1, max_length=64)


class JudgeOverrideRequest(_StrictReq):
    answer_id: str = Field(..., min_length=1)
    judge_total: float = Field(..., ge=0.0, le=10.0)
    judge_reason: str = Field(..., min_length=1, max_length=1000)


class JudgeUnlockRequest(_StrictReq):
    reason: str = Field(..., min_length=1, max_length=1000)


class JudgeUnpauseRequest(_StrictReq):
    reason: str = Field(default="", max_length=500)


class JudgeFollowupRequest(_StrictReq):
    question_id: str = Field(..., min_length=1)
    prompt: str = Field(..., min_length=1, max_length=1000)


def get_exam_service(request: Request) -> ExamService:
    return request.app.state.exam_service


def get_repo_ingestor(request: Request):
    return request.app.state.repo_ingestor


def get_repo_analyzer(request: Request) -> RepoAnalyzer:
    return request.app.state.repo_analyzer


def require_judge_pin(
    request: Request,
    x_judge_pin: str | None = Header(default=None, alias="X-Judge-Pin"),
) -> None:
    expected = request.app.state.settings.judge_pin
    if not x_judge_pin or not hmac.compare_digest(x_judge_pin.strip(), expected):
        raise ExamDomainError(
            code="JUDGE_UNAUTHORIZED",
            status_code=401,
            message="Valid judge PIN is required.",
        )


# ---------------------------------------------------------------------------
# Student Endpoints (secrets, key points, verdicts, and scores never leaked)
# ---------------------------------------------------------------------------


@router.post("/api/v1/exams", status_code=status.HTTP_201_CREATED)
def create_exam(
    payload: CreateExamRequest,
    ingestor=Depends(get_repo_ingestor),
    analyzer: RepoAnalyzer = Depends(get_repo_analyzer),
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    ingested = ingestor(payload.github_url)
    analysis = analyzer.analyze(ingested)
    exam = service.create_exam(
        ingested=ingested,
        analysis=analysis,
        student_name=payload.student_name,
        pass_mark=payload.pass_mark,
        total_time_seconds=payload.total_time_seconds,
        round_time_seconds=payload.round_time_seconds,
    )
    return service.to_student_view(exam)


@router.post("/api/v1/exams/demo-rehearsed", status_code=status.HTTP_201_CREATED)
def create_rehearsed_demo_exam(
    payload: CreateDemoExamRequest,
    analyzer: RepoAnalyzer = Depends(get_repo_analyzer),
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    ingested = build_rehearsed_demo_ingested_repo()
    analysis = analyzer.analyze(ingested)
    exam = service.create_exam(
        ingested=ingested,
        analysis=analysis,
        student_name=payload.student_name,
        is_rehearsed_demo=True,
    )
    return service.to_student_view(exam)


@router.get("/api/v1/exams/{exam_id}")
def get_exam_state(
    exam_id: str,
    tab_id: str | None = None,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.get_exam(exam_id)
    if exam.active_tab_id and tab_id and exam.active_tab_id != tab_id:
        raise ExamDomainError(
            code="SESSION_ACTIVE_IN_ANOTHER_TAB",
            status_code=409,
            message="This exam session is already active in another browser tab or window.",
        )
    return service.to_student_view(exam)


@router.post("/api/v1/exams/{exam_id}/consent")
def submit_consent(
    exam_id: str,
    payload: ConsentRequest,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.give_consent_and_start_round1(
        exam_id,
        consent_accepted=payload.consent_accepted,
        fullscreen_entered=payload.fullscreen_entered,
        fullscreen_supported=payload.fullscreen_supported,
        mic_tested=payload.mic_tested,
        tab_id=payload.tab_id,
    )
    return service.to_student_view(exam)


@router.post("/api/v1/exams/{exam_id}/enter-round2")
def enter_round2(
    exam_id: str,
    payload: EnterRound2Request,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.enter_round2(exam_id, tab_id=payload.tab_id)
    return service.to_student_view(exam)


@router.post("/api/v1/exams/{exam_id}/answers")
def submit_typed_answer(
    exam_id: str,
    payload: SubmitTypedAnswerRequest,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam, ans = service.submit_typed_answer(
        exam_id,
        question_id=payload.question_id,
        answer_text=payload.answer_text,
        mode=payload.mode,
        tab_id=payload.tab_id,
    )
    view = service.to_student_view(exam)
    view["last_answer"] = {
        "answer_id": ans.answer_id,
        "question_id": ans.question_id,
        "status": ans.status.value,
        "acknowledgement": "Thank you. Answer recorded.",
    }
    return view


@router.post("/api/v1/exams/{exam_id}/audio")
async def submit_audio_answer(
    exam_id: str,
    question_id: str = Form(...),
    tab_id: str | None = Form(default=None),
    file: UploadFile = File(...),
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    audio_bytes = await file.read()
    exam, ans = service.submit_audio_answer(
        exam_id,
        question_id=question_id,
        audio_bytes=audio_bytes,
        filename=file.filename or "answer.webm",
        content_type=file.content_type or "audio/webm",
        tab_id=tab_id,
    )
    view = service.to_student_view(exam)
    view["audio_answer"] = {
        "answer_id": ans.answer_id,
        "question_id": ans.question_id,
        "raw_text": ans.raw_text,
        "stt_quality": ans.stt_quality,
        "corrections": [c.model_dump() for c in ans.corrections],
        "status": ans.status.value,
        "acknowledgement": "Thank you. Answer recorded.",
    }
    return view


@router.post("/api/v1/exams/{exam_id}/answers/{answer_id}/corrections")
def confirm_speech_corrections(
    exam_id: str,
    answer_id: str,
    payload: ApplyCorrectionsRequest,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam, ans = service.apply_speech_corrections(
        exam_id,
        answer_id=answer_id,
        accepted_suggestion_ids=payload.accepted_suggestion_ids,
        tab_id=payload.tab_id,
    )
    view = service.to_student_view(exam)
    view["last_answer"] = {
        "answer_id": ans.answer_id,
        "question_id": ans.question_id,
        "final_text": ans.final_text,
        "status": ans.status.value,
        "acknowledgement": "Thank you. Corrections saved.",
    }
    return view


@router.get("/api/v1/exams/{exam_id}/answers/{answer_id}/status")
def get_answer_job_status(
    exam_id: str,
    answer_id: str,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.get_exam(exam_id)
    ans = next((a for a in exam.answers if a.answer_id == answer_id), None)
    if ans is None:
        raise ExamDomainError(code="ANSWER_NOT_FOUND", status_code=404, message="Answer not found.")
    return {
        "answer_id": ans.answer_id,
        "question_id": ans.question_id,
        "status": ans.status.value,
    }


@router.post("/api/v1/exams/{exam_id}/hint")
def request_hint(
    exam_id: str,
    payload: RequestHintBody,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam, hint_text, hints_used = service.request_hint(
        exam_id,
        question_id=payload.question_id,
        tab_id=payload.tab_id,
    )
    return {
        "exam_id": exam.id,
        "question_id": payload.question_id,
        "hint": hint_text,
        "hints_used": hints_used,
        "hints_remaining": 2 - hints_used,
    }


@router.post("/api/v1/exams/{exam_id}/incidents")
def report_incident(
    exam_id: str,
    payload: IncidentRequest,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.record_incident(
        exam_id,
        incident_type=payload.type,
        duration_seconds=payload.duration_seconds,
        detail=payload.detail,
        tab_id=payload.tab_id,
    )
    return service.to_student_view(exam)


@router.post("/api/v1/exams/{exam_id}/heartbeat")
def send_heartbeat(
    exam_id: str,
    payload: HeartbeatRequest,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.heartbeat(
        exam_id,
        tab_id=payload.tab_id,
        live_caption=payload.live_caption,
    )
    return service.to_student_view(exam)


@router.get("/api/v1/exams/{exam_id}/report")
def get_student_final_report(
    exam_id: str,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.get_exam(exam_id)
    if exam.state.value != "finalized":
        raise ExamDomainError(
            code="REPORT_NOT_FINALIZED",
            status_code=409,
            message="The report will be available after the judge finalizes the exam.",
        )
    return service.build_final_report(exam)


# ---------------------------------------------------------------------------
# Judge Console Endpoints (PIN required)
# ---------------------------------------------------------------------------


@router.post("/api/v1/judge/auth")
def judge_auth(request: Request, payload: JudgeAuthRequest) -> dict[str, Any]:
    expected = request.app.state.settings.judge_pin
    if not hmac.compare_digest(payload.pin.strip(), expected):
        raise ExamDomainError(
            code="JUDGE_UNAUTHORIZED",
            status_code=401,
            message="Incorrect judge PIN.",
        )
    return {"authenticated": True}


@router.get("/api/v1/judge/exams", dependencies=[Depends(require_judge_pin)])
def list_judge_exams(service: ExamService = Depends(get_exam_service)) -> dict[str, Any]:
    exams = service._store.list_recent(limit=25)
    return {
        "exams": [
            {
                "exam_id": e.id,
                "student": e.student,
                "repo_name": e.repo_name,
                "state": e.state.value,
                "paused": e.paused,
                "updated_at": e.updated_at.isoformat(),
            }
            for e in exams
        ]
    }


@router.get("/api/v1/judge/exams/{exam_id}", dependencies=[Depends(require_judge_pin)])
def get_judge_exam_view(
    exam_id: str,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.get_exam(exam_id)
    return service.to_judge_view(exam)


@router.post("/api/v1/judge/exams/{exam_id}/override", dependencies=[Depends(require_judge_pin)])
def judge_override_score(
    exam_id: str,
    payload: JudgeOverrideRequest,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.judge_override_score(
        exam_id,
        answer_id=payload.answer_id,
        judge_total=payload.judge_total,
        judge_reason=payload.judge_reason,
    )
    return service.to_judge_view(exam)


@router.post("/api/v1/judge/exams/{exam_id}/unlock-round2", dependencies=[Depends(require_judge_pin)])
def judge_unlock_round2(
    exam_id: str,
    payload: JudgeUnlockRequest,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.judge_unlock_round2(exam_id, reason=payload.reason)
    return service.to_judge_view(exam)


@router.post("/api/v1/judge/exams/{exam_id}/unpause", dependencies=[Depends(require_judge_pin)])
def judge_unpause(
    exam_id: str,
    payload: JudgeUnpauseRequest,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.judge_unpause(exam_id, reason=payload.reason)
    return service.to_judge_view(exam)


@router.post("/api/v1/judge/exams/{exam_id}/follow-up", dependencies=[Depends(require_judge_pin)])
def judge_send_followup(
    exam_id: str,
    payload: JudgeFollowupRequest,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.judge_send_followup(
        exam_id,
        question_id=payload.question_id,
        prompt=payload.prompt,
    )
    return service.to_judge_view(exam)


@router.post("/api/v1/judge/exams/{exam_id}/finalize", dependencies=[Depends(require_judge_pin)])
def judge_finalize(
    exam_id: str,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.judge_finalize(exam_id)
    return service.build_final_report(exam)


@router.get("/api/v1/judge/exams/{exam_id}/report", dependencies=[Depends(require_judge_pin)])
def get_judge_report(
    exam_id: str,
    service: ExamService = Depends(get_exam_service),
) -> dict[str, Any]:
    exam = service.get_exam(exam_id)
    return service.build_final_report(exam)
