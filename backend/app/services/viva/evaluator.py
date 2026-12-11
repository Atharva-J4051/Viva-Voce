"""Answer evaluator and single-follow-up logic for VivaVoce AI."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Protocol

from app.services.viva.evidence_validator import ensure_valid_code_evidence
from app.services.viva.models import (
    AnswerEvaluation,
    AnswerType,
    AssessmentLabel,
    FollowUpQuestion,
    FollowUpTriggerReason,
    RepoAnalysisOutput,
    VivaQuestion,
)

_FOLLOWUP_TRIGGER_LABELS = {
    AssessmentLabel.VAGUE,
    AssessmentLabel.INCOMPLETE,
    AssessmentLabel.INCONSISTENT,
}


class AnswerEvaluatorLLM(Protocol):
    """Provider-agnostic injectable interface for evaluating a student's answer."""

    def evaluate_answer(
        self,
        *,
        question: VivaQuestion,
        student_answer: str,
        turn_type: AnswerType,
        main_answer: str | None = None,
        followup_question: FollowUpQuestion | None = None,
        previous_errors: list[str] | None = None,
    ) -> str | Mapping[str, Any]:
        """Return structured JSON/dict matching AnswerEvaluation."""


def _require_non_empty_text(value: str, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must not be empty or whitespace-only.")
    return value.strip()


def _parse_evaluation_output(
    raw_output: str | Mapping[str, Any],
    *,
    expected_turn_type: AnswerType,
) -> AnswerEvaluation:
    if isinstance(raw_output, str):
        parsed = json.loads(raw_output)
    elif isinstance(raw_output, Mapping):
        parsed = dict(raw_output)
    else:
        raise TypeError("LLM evaluation output must be a JSON string or mapping.")

    evaluation = AnswerEvaluation.model_validate(parsed)
    if evaluation.turn_type != expected_turn_type:
        raise ValueError(
            f"Expected evaluation turn_type {expected_turn_type.value!r}, "
            f"got {evaluation.turn_type.value!r}."
        )
    return evaluation


def _build_conservative_fallback(
    question: VivaQuestion,
    *,
    turn_type: AnswerType,
) -> AnswerEvaluation:
    """Return a safe non-speculative evaluation when LLM output is unavailable or invalid."""
    evidence = question.evidence
    summary = (
        f"Automated answer assessment could not be completed for `{evidence.symbol_name}` "
        f"(`{evidence.file_path}`, lines {evidence.start_line}-{evidence.end_line}); "
        f"insufficient assessable verification without human review."
    )
    return AnswerEvaluation(
        turn_type=turn_type,
        assessment_label=AssessmentLabel.NOT_ASSESSABLE,
        comprehension_summary=summary,
        matched_concepts=[],
        missing_or_inconsistent_points=[
            "Automated semantic evaluation was unavailable; human review is required."
        ],
        needs_followup=False,
        followup_prompt=None,
    )


def _evaluate_turn(
    *,
    question: VivaQuestion,
    student_answer: str,
    turn_type: AnswerType,
    llm_client: AnswerEvaluatorLLM | None,
    analysis: RepoAnalysisOutput | None = None,
    main_answer: str | None = None,
    followup_question: FollowUpQuestion | None = None,
) -> AnswerEvaluation:
    if analysis is not None:
        ensure_valid_code_evidence(
            question.evidence,
            analysis,
            expected_repo_url=analysis.repo_url,
        )

    if llm_client is None:
        return _build_conservative_fallback(question, turn_type=turn_type)

    previous_errors: list[str] | None = None
    for attempt in range(1, 3):
        try:
            raw = llm_client.evaluate_answer(
                question=question,
                student_answer=student_answer,
                turn_type=turn_type,
                main_answer=main_answer,
                followup_question=followup_question,
                previous_errors=previous_errors,
            )
            return _parse_evaluation_output(raw, expected_turn_type=turn_type)
        except Exception as exc:
            previous_errors = [f"Attempt {attempt} failed: {exc}"]

    return _build_conservative_fallback(question, turn_type=turn_type)


def evaluate_main_answer(
    question: VivaQuestion,
    answer_text: str,
    *,
    llm_client: AnswerEvaluatorLLM | None = None,
    analysis: RepoAnalysisOutput | None = None,
) -> AnswerEvaluation:
    """Evaluate a student's main answer against the question's code evidence and concepts."""
    cleaned_answer = _require_non_empty_text(answer_text, "answer_text")
    return _evaluate_turn(
        question=question,
        student_answer=cleaned_answer,
        turn_type=AnswerType.MAIN,
        llm_client=llm_client,
        analysis=analysis,
    )


def create_followup_question(
    question: VivaQuestion,
    evaluation: AnswerEvaluation,
    *,
    existing_followup: FollowUpQuestion | None = None,
) -> FollowUpQuestion | None:
    """Create at most one grounded FollowUpQuestion when permitted by main evaluation."""
    if existing_followup is not None:
        raise ValueError(
            f"Question {question.question_id!r} already has a follow-up "
            f"({existing_followup.followup_id!r}); at most one follow-up is allowed."
        )

    if evaluation.turn_type != AnswerType.MAIN:
        raise ValueError("Follow-up questions can only be created from a main turn evaluation.")

    if not evaluation.needs_followup:
        return None

    if evaluation.assessment_label not in _FOLLOWUP_TRIGGER_LABELS:
        raise ValueError(
            f"Follow-up not permitted for assessment_label {evaluation.assessment_label.value!r}."
        )

    if not evaluation.followup_prompt:
        raise ValueError("followup_prompt must be present when needs_followup is True.")

    return FollowUpQuestion(
        followup_id=f"{question.question_id}_fu_1",
        parent_question_id=question.question_id,
        trigger_reason=FollowUpTriggerReason(evaluation.assessment_label.value),
        prompt=evaluation.followup_prompt,
        evidence=question.evidence,
    )


def evaluate_followup_answer(
    question: VivaQuestion,
    main_answer: str,
    followup_question: FollowUpQuestion,
    followup_answer: str,
    *,
    llm_client: AnswerEvaluatorLLM | None = None,
    analysis: RepoAnalysisOutput | None = None,
) -> AnswerEvaluation:
    """Evaluate a student's follow-up answer with no second follow-up permitted."""
    cleaned_main = _require_non_empty_text(main_answer, "main_answer")
    cleaned_followup = _require_non_empty_text(followup_answer, "followup_answer")

    expected_followup_id = f"{question.question_id}_fu_1"
    if followup_question.parent_question_id != question.question_id:
        raise ValueError(
            f"followup_question.parent_question_id {followup_question.parent_question_id!r} "
            f"does not match question_id {question.question_id!r}."
        )
    if followup_question.followup_id != expected_followup_id:
        raise ValueError(
            f"followup_question.followup_id {followup_question.followup_id!r} "
            f"must equal {expected_followup_id!r}."
        )

    return _evaluate_turn(
        question=question,
        student_answer=cleaned_followup,
        turn_type=AnswerType.FOLLOWUP,
        llm_client=llm_client,
        analysis=analysis,
        main_answer=cleaned_main,
        followup_question=followup_question,
    )
