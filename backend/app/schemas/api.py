"""Pydantic v2 HTTP API schemas aligned with docs/API_CONTRACT.md."""

from __future__ import annotations

from typing import Any

from pydantic import Field, StrictInt

from app.services.viva.models import (
    AnswerType,
    AssessmentLabel,
    CodeEvidence,
    CognitiveTier,
    FollowUpQuestion,
    SessionStatus,
    StrictModel,
    VivaQuestion,
)


class ErrorDetail(StrictModel):
    """Structured error body inside the consistent ErrorResponse envelope."""

    code: str = Field(..., min_length=1)
    message: str = Field(..., min_length=1)
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(StrictModel):
    """Consistent error envelope returned by all 4xx/5xx API responses."""

    error: ErrorDetail


class HealthResponse(StrictModel):
    """Response payload for healthcheck endpoints."""

    status: str = "ok"


class CreateSessionRequest(StrictModel):
    """Request payload for creating a viva session from a public GitHub URL."""

    github_url: str = Field(..., min_length=1, max_length=500)


class ActiveQuestionPayload(StrictModel):
    """Frontend-safe active main or follow-up question (omits expected_concepts)."""

    question_id: str = Field(..., min_length=1)
    parent_question_id: str | None = None
    order: StrictInt = Field(..., ge=1)
    turn_type: AnswerType
    cognitive_tier: CognitiveTier
    prompt: str = Field(..., min_length=1)
    evidence: CodeEvidence


class SessionStateResponse(StrictModel):
    """Response payload for POST /api/v1/sessions and GET /api/v1/sessions/{id}."""

    session_id: str = Field(..., min_length=1)
    repo_url: str
    status: SessionStatus
    total_questions: StrictInt = Field(..., ge=0)
    current_question_index: StrictInt = Field(..., ge=0)
    analysis_warnings: list[str] = Field(default_factory=list)
    active_question: ActiveQuestionPayload | None = None


class LastEvaluationPayload(StrictModel):
    """Compact evaluation summary returned after submitting a student answer."""

    question_id: str = Field(..., min_length=1)
    turn_type: AnswerType
    assessment_label: AssessmentLabel
    comprehension_summary: str = Field(..., min_length=1)


class SubmitAnswerResponse(StrictModel):
    """Response payload for POST /api/v1/sessions/{session_id}/answers."""

    session_id: str = Field(..., min_length=1)
    status: SessionStatus
    current_question_index: StrictInt = Field(..., ge=0)
    total_questions: StrictInt = Field(..., ge=0)
    last_evaluation: LastEvaluationPayload
    next_question: ActiveQuestionPayload | None = None


def active_question_from_viva_question(question: VivaQuestion) -> ActiveQuestionPayload:
    """Convert an internal VivaQuestion to an ActiveQuestionPayload without answer keys."""
    return ActiveQuestionPayload(
        question_id=question.question_id,
        parent_question_id=None,
        order=question.order,
        turn_type=AnswerType.MAIN,
        cognitive_tier=question.cognitive_tier,
        prompt=question.prompt,
        evidence=question.evidence,
    )


def active_question_from_followup(
    followup: FollowUpQuestion,
    *,
    parent_question: VivaQuestion,
) -> ActiveQuestionPayload:
    """Convert an internal FollowUpQuestion to an ActiveQuestionPayload."""
    return ActiveQuestionPayload(
        question_id=followup.followup_id,
        parent_question_id=followup.parent_question_id,
        order=parent_question.order,
        turn_type=AnswerType.FOLLOWUP,
        cognitive_tier=parent_question.cognitive_tier,
        prompt=followup.prompt,
        evidence=followup.evidence,
    )
