"""Comprehensive unit tests for VivaVoce answer evaluation and single follow-up logic."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services.viva.evaluator import (
    create_followup_question,
    evaluate_followup_answer,
    evaluate_main_answer,
)
from app.services.viva.models import (
    AnswerEvaluation,
    AnswerType,
    AssessmentLabel,
    CodeEvidence,
    CodeHotspot,
    CognitiveTier,
    FollowUpQuestion,
    FollowUpTriggerReason,
    RepoAnalysisOutput,
    SymbolType,
    VivaQuestion,
)

REPO_URL = "https://github.com/example-team/sample-app"

SNIPPET = (
    "def verify_token(token: str) -> dict:\n"
    "    if not token:\n"
    "        raise ValueError('Missing token')\n"
    "    return {'sub': token}"
)


def _make_analysis() -> RepoAnalysisOutput:
    return RepoAnalysisOutput(
        repo_url=REPO_URL,
        supported_languages=["python"],
        hotspots=[
            CodeHotspot(
                hotspot_id="hs_1",
                file_path="app/auth.py",
                language="python",
                symbol_name="verify_token",
                symbol_type=SymbolType.FUNCTION,
                start_line=14,
                end_line=17,
                snippet=SNIPPET,
                line_count=45,
                hotspot_score=0.95,
                hotspot_reasons=["validates empty token input"],
                suggested_tiers=[CognitiveTier.CODE_WALKTHROUGH],
            )
        ],
    )


def _make_question(order: int = 1) -> VivaQuestion:
    return VivaQuestion(
        question_id=f"q_{order}",
        order=order,
        cognitive_tier=CognitiveTier.CODE_WALKTHROUGH,
        prompt="In `verify_token`, walk through what happens when an empty string vs valid string is passed.",
        evidence=CodeEvidence(
            hotspot_id="hs_1",
            file_path="app/auth.py",
            symbol_name="verify_token",
            start_line=14,
            end_line=17,
            snippet=SNIPPET,
        ),
        expected_concepts=[
            "checks whether token is empty",
            "raises ValueError on empty token",
            "returns dict containing sub on valid token",
        ],
    )


class StubEvaluatorLLM:
    """Fake injectable LLM client returning scripted evaluation responses."""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def evaluate_answer(
        self,
        *,
        question: VivaQuestion,
        student_answer: str,
        turn_type: AnswerType,
        main_answer: str | None = None,
        followup_question: FollowUpQuestion | None = None,
        previous_errors: list[str] | None = None,
    ) -> Any:
        self.calls.append(
            {
                "question_id": question.question_id,
                "student_answer": student_answer,
                "turn_type": turn_type,
                "main_answer": main_answer,
                "followup_question": followup_question,
                "previous_errors": previous_errors,
            }
        )
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_sufficient_main_answer_returns_no_followup() -> None:
    question = _make_question(1)
    llm = StubEvaluatorLLM(
        [
            json.dumps(
                {
                    "turn_type": "main",
                    "assessment_label": "sufficient",
                    "comprehension_summary": "Accurately traced empty check, ValueError, and dict return.",
                    "matched_concepts": [
                        "checks whether token is empty",
                        "raises ValueError on empty token",
                        "returns dict containing sub on valid token",
                    ],
                    "missing_or_inconsistent_points": [],
                    "needs_followup": False,
                    "followup_prompt": None,
                }
            )
        ]
    )

    evaluation = evaluate_main_answer(
        question,
        "If token is empty it raises ValueError('Missing token'); otherwise it returns {'sub': token}.",
        llm_client=llm,
        analysis=_make_analysis(),
    )

    assert evaluation.turn_type == AnswerType.MAIN
    assert evaluation.assessment_label == AssessmentLabel.SUFFICIENT
    assert evaluation.needs_followup is False
    assert evaluation.followup_prompt is None
    assert create_followup_question(question, evaluation) is None


@pytest.mark.parametrize(
    ("label", "trigger_reason", "followup_prompt"),
    [
        (
            "incomplete",
            FollowUpTriggerReason.INCOMPLETE,
            "Which exact exception is raised on empty input, and what does verify_token return when valid?",
        ),
        (
            "vague",
            FollowUpTriggerReason.VAGUE,
            "You said it handles errors—which line checks the token and what does it raise?",
        ),
        (
            "inconsistent",
            FollowUpTriggerReason.INCONSISTENT,
            "You mentioned it returns None on empty input, but what do lines 15-16 actually execute?",
        ),
    ],
)
def test_followup_generated_only_for_permitted_labels_with_grounded_evidence(
    label: str,
    trigger_reason: FollowUpTriggerReason,
    followup_prompt: str,
) -> None:
    question = _make_question(order=2)
    llm = StubEvaluatorLLM(
        [
            {
                "turn_type": "main",
                "assessment_label": label,
                "comprehension_summary": f"Answer assessed as {label}.",
                "matched_concepts": ["checks whether token is empty"],
                "missing_or_inconsistent_points": ["exception type or return behavior"],
                "needs_followup": True,
                "followup_prompt": followup_prompt,
            }
        ]
    )

    evaluation = evaluate_main_answer(question, "It checks the token and handles errors.", llm_client=llm)
    followup = create_followup_question(question, evaluation)

    assert evaluation.needs_followup is True
    assert followup is not None
    assert followup.followup_id == "q_2_fu_1"
    assert followup.parent_question_id == "q_2"
    assert followup.trigger_reason == trigger_reason
    assert followup.prompt == followup_prompt
    assert followup.evidence == question.evidence


@pytest.mark.parametrize("label", ["incorrect", "not_assessable"])
def test_incorrect_and_not_assessable_answers_do_not_generate_followup(label: str) -> None:
    question = _make_question(1)
    llm = StubEvaluatorLLM(
        [
            {
                "turn_type": "main",
                "assessment_label": label,
                "comprehension_summary": f"Answer was {label}.",
                "matched_concepts": [],
                "missing_or_inconsistent_points": ["did not explain code behavior"],
                "needs_followup": False,
                "followup_prompt": None,
            }
        ]
    )

    evaluation = evaluate_main_answer(question, "I am not sure what this does.", llm_client=llm)

    assert evaluation.assessment_label == AssessmentLabel(label)
    assert evaluation.needs_followup is False
    assert create_followup_question(question, evaluation) is None


def test_followup_answer_evaluation_receives_context_and_forbids_second_followup() -> None:
    question = _make_question(1)
    followup_q = FollowUpQuestion(
        followup_id="q_1_fu_1",
        parent_question_id="q_1",
        trigger_reason=FollowUpTriggerReason.INCOMPLETE,
        prompt="Which exact exception is raised on empty input?",
        evidence=question.evidence,
    )
    llm = StubEvaluatorLLM(
        [
            {
                "turn_type": "followup",
                "assessment_label": "sufficient",
                "comprehension_summary": "Student correctly identified ValueError and dict return.",
                "matched_concepts": ["raises ValueError on empty token"],
                "missing_or_inconsistent_points": [],
                "needs_followup": False,
                "followup_prompt": None,
            }
        ]
    )

    evaluation = evaluate_followup_answer(
        question,
        "It checks if token is empty.",
        followup_q,
        "It raises ValueError with Missing token and returns {'sub': token}.",
        llm_client=llm,
        analysis=_make_analysis(),
    )

    assert evaluation.turn_type == AnswerType.FOLLOWUP
    assert evaluation.assessment_label == AssessmentLabel.SUFFICIENT
    assert evaluation.needs_followup is False
    assert evaluation.followup_prompt is None
    assert len(llm.calls) == 1
    assert llm.calls[0]["main_answer"] == "It checks if token is empty."
    assert llm.calls[0]["followup_question"] == followup_q


def test_no_second_followup_enforced_by_creator_and_llm_guard() -> None:
    question = _make_question(1)
    main_eval = AnswerEvaluation(
        turn_type=AnswerType.MAIN,
        assessment_label=AssessmentLabel.INCOMPLETE,
        comprehension_summary="Partial answer.",
        needs_followup=True,
        followup_prompt="What exception is raised?",
    )
    first_followup = create_followup_question(question, main_eval)
    assert first_followup is not None

    with pytest.raises(ValueError, match="at most one follow-up"):
        create_followup_question(question, main_eval, existing_followup=first_followup)

    # Even if LLM attempts needs_followup=True on a follow-up turn, it is rejected, retried, and falls back safely
    illegal_second_followup = {
        "turn_type": "followup",
        "assessment_label": "incomplete",
        "comprehension_summary": "Still missing details.",
        "matched_concepts": [],
        "missing_or_inconsistent_points": ["missing return dict"],
        "needs_followup": True,
        "followup_prompt": "Can you ask one more time?",
    }
    llm = StubEvaluatorLLM([illegal_second_followup, illegal_second_followup])

    fu_eval = evaluate_followup_answer(
        question,
        "Checks empty.",
        first_followup,
        "Maybe an error?",
        llm_client=llm,
    )

    assert len(llm.calls) == 2
    assert fu_eval.turn_type == AnswerType.FOLLOWUP
    assert fu_eval.needs_followup is False
    assert fu_eval.followup_prompt is None
    assert fu_eval.assessment_label == AssessmentLabel.NOT_ASSESSABLE


def test_malformed_llm_output_hidden_cot_and_wrong_turn_type_retry_once() -> None:
    question = _make_question(1)
    valid_response = {
        "turn_type": "main",
        "assessment_label": "sufficient",
        "comprehension_summary": "Accurate trace of verify_token.",
        "matched_concepts": ["checks whether token is empty"],
        "missing_or_inconsistent_points": [],
        "needs_followup": False,
        "followup_prompt": None,
    }

    # Case A: malformed JSON on attempt 1 -> retry succeeds on attempt 2
    llm_malformed = StubEvaluatorLLM(["{bad json", valid_response])
    res_a = evaluate_main_answer(question, "Raises ValueError if empty.", llm_client=llm_malformed)
    assert res_a.assessment_label == AssessmentLabel.SUFFICIENT
    assert len(llm_malformed.calls) == 2
    assert llm_malformed.calls[1]["previous_errors"] is not None

    # Case B: hidden chain_of_thought field on attempt 1 -> rejected and retried
    with_cot = {**valid_response, "chain_of_thought": "hidden reasoning"}
    llm_cot = StubEvaluatorLLM([with_cot, valid_response])
    res_b = evaluate_main_answer(question, "Raises ValueError if empty.", llm_client=llm_cot)
    assert res_b.assessment_label == AssessmentLabel.SUFFICIENT
    assert len(llm_cot.calls) == 2

    # Case C: wrong turn_type returned on attempt 1 during followup -> rejected and retried
    followup_q = FollowUpQuestion(
        followup_id="q_1_fu_1",
        parent_question_id="q_1",
        trigger_reason=FollowUpTriggerReason.INCOMPLETE,
        prompt="Which exception?",
        evidence=question.evidence,
    )
    wrong_turn = {**valid_response, "turn_type": "main"}
    valid_fu = {**valid_response, "turn_type": "followup"}
    llm_wrong_turn = StubEvaluatorLLM([wrong_turn, valid_fu])
    res_c = evaluate_followup_answer(
        question,
        "Checks empty.",
        followup_q,
        "ValueError.",
        llm_client=llm_wrong_turn,
    )
    assert res_c.turn_type == AnswerType.FOLLOWUP
    assert len(llm_wrong_turn.calls) == 2


def test_deterministic_fallback_after_retry_failure_is_conservative_and_unbiased() -> None:
    question = _make_question(1)
    # LLM triggers follow-up on forbidden label 'sufficient' twice -> fallback
    forbidden_followup = {
        "turn_type": "main",
        "assessment_label": "sufficient",
        "comprehension_summary": "Looks okay.",
        "matched_concepts": [],
        "missing_or_inconsistent_points": [],
        "needs_followup": True,
        "followup_prompt": "Follow up anyway?",
    }
    llm = StubEvaluatorLLM([forbidden_followup, TimeoutError("timeout")])

    fallback_eval = evaluate_main_answer(
        question,
        "It validates the token and raises ValueError if empty.",
        llm_client=llm,
    )

    assert len(llm.calls) == 2
    assert fallback_eval.turn_type == AnswerType.MAIN
    assert fallback_eval.assessment_label == AssessmentLabel.NOT_ASSESSABLE
    assert fallback_eval.needs_followup is False
    assert fallback_eval.followup_prompt is None
    assert fallback_eval.matched_concepts == []
    assert "verify_token" in fallback_eval.comprehension_summary
    assert "app/auth.py" in fallback_eval.comprehension_summary
    assert "authored" not in fallback_eval.comprehension_summary.lower()
    assert "you wrote" not in fallback_eval.comprehension_summary.lower()


def test_empty_answer_and_mismatched_followup_ids_raise_value_error() -> None:
    question = _make_question(1)

    with pytest.raises(ValueError, match="empty"):
        evaluate_main_answer(question, "   ")

    wrong_followup = FollowUpQuestion(
        followup_id="q_2_fu_1",
        parent_question_id="q_2",
        trigger_reason=FollowUpTriggerReason.VAGUE,
        prompt="Clarify?",
        evidence=question.evidence,
    )
    with pytest.raises(ValueError, match="does not match"):
        evaluate_followup_answer(question, "Main answer.", wrong_followup, "Followup answer.")
