"""FastAPI HTTP routes aligned with docs/API_CONTRACT.md."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, Depends, Request, status

from app.schemas.api import (
    ActiveQuestionPayload,
    CreateSessionRequest,
    HealthResponse,
    LastEvaluationPayload,
    SessionStateResponse,
    SubmitAnswerResponse,
    active_question_from_followup,
    active_question_from_viva_question,
)
from app.services.analyzer_interface import RepoAnalyzer
from app.services.ingestion.repo_ingestor import IngestedRepository
from app.services.viva.models import (
    FollowUpQuestion,
    SessionStatus,
    SubmitAnswerRequest,
    VivaQuestion,
    VivaReport,
    VivaSession,
)
from app.services.viva.session_engine import VivaSessionEngine

router = APIRouter()


class ApiDomainError(Exception):
    """HTTP-mapped domain error raised at route boundaries."""

    def __init__(
        self,
        *,
        code: str,
        status_code: int,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.status_code = status_code
        self.message = message
        self.details = details or {}
        super().__init__(message)


def get_repo_ingestor(request: Request) -> Callable[[str], IngestedRepository]:
    return request.app.state.repo_ingestor


def get_repo_analyzer(request: Request) -> RepoAnalyzer:
    return request.app.state.repo_analyzer


def get_session_engine(request: Request) -> VivaSessionEngine:
    return request.app.state.session_engine


def _serialize_active_question(
    session: VivaSession,
    prompt_obj: VivaQuestion | FollowUpQuestion | None,
) -> ActiveQuestionPayload | None:
    if prompt_obj is None:
        return None
    if isinstance(prompt_obj, FollowUpQuestion):
        parent_question = session.questions[session.current_question_index]
        return active_question_from_followup(prompt_obj, parent_question=parent_question)
    return active_question_from_viva_question(prompt_obj)


def _to_session_state_response(
    session: VivaSession,
    engine: VivaSessionEngine,
) -> SessionStateResponse:
    active_prompt = engine.get_active_prompt(session.session_id)
    return SessionStateResponse(
        session_id=session.session_id,
        repo_url=session.repo_url,
        status=session.status,
        total_questions=len(session.questions),
        current_question_index=session.current_question_index,
        analysis_warnings=session.analysis_warnings,
        active_question=_serialize_active_question(session, active_prompt),
    )


@router.get("/health", response_model=HealthResponse, tags=["health"])
@router.get("/api/v1/health", response_model=HealthResponse, tags=["health"])
def health_check() -> HealthResponse:
    """Return service liveness indicator."""
    return HealthResponse(status="ok")


@router.post(
    "/api/v1/sessions",
    response_model=SessionStateResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["sessions"],
)
def create_session(
    payload: CreateSessionRequest,
    ingestor: Callable[[str], IngestedRepository] = Depends(get_repo_ingestor),
    analyzer: RepoAnalyzer = Depends(get_repo_analyzer),
    engine: VivaSessionEngine = Depends(get_session_engine),
) -> SessionStateResponse:
    """Validate GitHub URL, safely ingest repo, analyze code, and start viva session."""
    ingested = ingestor(payload.github_url)
    analysis = analyzer.analyze(ingested)
    session = engine.create_session(analysis)

    if session.status == SessionStatus.INSUFFICIENT_EVIDENCE:
        raise ApiDomainError(
            code="INSUFFICIENT_CODE_EVIDENCE",
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            message=(
                "Repository does not contain enough supported source code evidence "
                "to start a grounded viva session."
            ),
            details={
                "session_id": session.session_id,
                "warnings": session.analysis_warnings,
            },
        )

    if session.status == SessionStatus.FAILED:
        raise ApiDomainError(
            code="SESSION_INITIALIZATION_FAILED",
            status_code=status.HTTP_502_BAD_GATEWAY,
            message="Failed to initialize viva session from repository analysis.",
            details={
                "session_id": session.session_id,
                "warnings": session.analysis_warnings,
            },
        )

    return _to_session_state_response(session, engine)


@router.get(
    "/api/v1/sessions/{session_id}",
    response_model=SessionStateResponse,
    tags=["sessions"],
)
def get_session_state(
    session_id: str,
    engine: VivaSessionEngine = Depends(get_session_engine),
) -> SessionStateResponse:
    """Fetch current viva session state, progress, and active prompt."""
    session = engine.get_session(session_id)
    return _to_session_state_response(session, engine)


@router.post(
    "/api/v1/sessions/{session_id}/answers",
    response_model=SubmitAnswerResponse,
    tags=["sessions"],
)
def submit_answer(
    session_id: str,
    payload: SubmitAnswerRequest,
    engine: VivaSessionEngine = Depends(get_session_engine),
) -> SubmitAnswerResponse:
    """Submit a typed answer for the active main question or single follow-up."""
    outcome = engine.submit_answer(session_id, payload)
    session = outcome.session

    next_question: ActiveQuestionPayload | None = None
    if outcome.next_followup is not None:
        parent_question = session.questions[session.current_question_index]
        next_question = active_question_from_followup(
            outcome.next_followup,
            parent_question=parent_question,
        )
    elif outcome.next_main_question is not None:
        next_question = active_question_from_viva_question(outcome.next_main_question)

    return SubmitAnswerResponse(
        session_id=session.session_id,
        status=session.status,
        current_question_index=session.current_question_index,
        total_questions=len(session.questions),
        last_evaluation=LastEvaluationPayload(
            question_id=payload.question_id,
            turn_type=outcome.evaluation.turn_type,
            assessment_label=outcome.evaluation.assessment_label,
            comprehension_summary=outcome.evaluation.comprehension_summary,
        ),
        next_question=next_question,
    )


@router.get(
    "/api/v1/sessions/{session_id}/report",
    response_model=VivaReport,
    tags=["sessions"],
)
def get_session_report(
    session_id: str,
    engine: VivaSessionEngine = Depends(get_session_engine),
) -> VivaReport:
    """Fetch the completed 4-dimension rubric report and transcript."""
    return engine.get_report(session_id)
