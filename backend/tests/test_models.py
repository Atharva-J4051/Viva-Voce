"""Comprehensive unit tests for VivaVoce AI Pydantic v2 domain models."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from pydantic import ValidationError

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services.viva.models import (
    AnswerEvaluation,
    AnswerType,
    AssessmentLabel,
    CodeEvidence,
    CodeHotspot,
    CodeReference,
    CognitiveTier,
    FollowUpQuestion,
    FollowUpTriggerReason,
    InputMode,
    QuestionTurn,
    RepoAnalysisOutput,
    RubricDimension,
    RubricDimensionScore,
    SessionStatus,
    SubmitAnswerRequest,
    SymbolType,
    TranscriptEntry,
    TranscriptFollowUp,
    VivaQuestion,
    VivaReport,
    VivaSession,
)

REPO_URL = "https://github.com/example-team/sample-app"
NOW = datetime(2026, 12, 11, 18, 15, 0, tzinfo=timezone.utc)


def _make_reference(
    file_path: str = "app/auth.py",
    symbol_name: str = "verify_token",
    start_line: int = 14,
    end_line: int = 28,
) -> CodeReference:
    return CodeReference(
        file_path=file_path,
        symbol_name=symbol_name,
        start_line=start_line,
        end_line=end_line,
    )


def _make_evidence(
    hotspot_id: str = "hs_1",
    file_path: str = "app/auth.py",
    symbol_name: str = "verify_token",
    start_line: int = 14,
    end_line: int = 28,
    snippet: str = "def verify_token(token: str) -> dict:\n    if not token:\n        raise ValueError('Missing token')",
) -> CodeEvidence:
    return CodeEvidence(
        hotspot_id=hotspot_id,
        file_path=file_path,
        symbol_name=symbol_name,
        start_line=start_line,
        end_line=end_line,
        snippet=snippet,
    )


def _make_question(
    order: int = 1,
    tier: CognitiveTier = CognitiveTier.CODE_WALKTHROUGH,
) -> VivaQuestion:
    return VivaQuestion(
        question_id=f"q_{order}",
        order=order,
        cognitive_tier=tier,
        prompt=f"Walk through function #{order}.",
        evidence=_make_evidence(hotspot_id=f"hs_{order}"),
        expected_concepts=["checks empty input", "raises ValueError"],
    )


def _make_followup(parent_question_id: str = "q_1") -> FollowUpQuestion:
    return FollowUpQuestion(
        followup_id=f"{parent_question_id}_fu_1",
        parent_question_id=parent_question_id,
        trigger_reason=FollowUpTriggerReason.INCOMPLETE,
        prompt="Which exact exception type is raised when token is empty?",
        evidence=_make_evidence(),
    )


def _make_evaluation(
    turn_type: AnswerType = AnswerType.MAIN,
    label: AssessmentLabel = AssessmentLabel.SUFFICIENT,
    needs_followup: bool = False,
    followup_prompt: str | None = None,
) -> AnswerEvaluation:
    return AnswerEvaluation(
        turn_type=turn_type,
        assessment_label=label,
        comprehension_summary="Explained the validation check and error path.",
        matched_concepts=["checks empty input"],
        missing_or_inconsistent_points=[] if label == AssessmentLabel.SUFFICIENT else ["missing exception type"],
        needs_followup=needs_followup,
        followup_prompt=followup_prompt,
    )


def _make_rubric() -> list[RubricDimensionScore]:
    return [
        RubricDimensionScore(
            dimension=RubricDimension.CONCEPTUAL_CLARITY,
            label="Conceptual Clarity",
            score=3,
            insufficient_evidence=False,
            rationale="Clearly explained purpose of token validation.",
            transcript_refs=["q_1", "q_1_fu_1"],
            code_evidence=[_make_reference()],
        ),
        RubricDimensionScore(
            dimension=RubricDimension.ARCHITECTURAL_REASONING,
            label="Architectural Reasoning",
            score=2,
            insufficient_evidence=False,
            rationale="Described helper separation with minor gaps on trade-offs.",
            transcript_refs=["q_2"],
            code_evidence=[_make_reference(file_path="app/service.py", symbol_name="process_order", start_line=10, end_line=34)],
        ),
        RubricDimensionScore(
            dimension=RubricDimension.CODE_COMPREHENSION,
            label="Code Comprehension",
            score=4,
            insufficient_evidence=False,
            rationale="Accurately traced execution paths.",
            transcript_refs=["q_1", "q_2", "q_3"],
            code_evidence=[_make_reference()],
        ),
        RubricDimensionScore(
            dimension=RubricDimension.EDGE_CASE_AWARENESS,
            label="Edge-Case Awareness",
            score=0,
            insufficient_evidence=True,
            rationale="Insufficient evidence collected for edge-case boundaries.",
            transcript_refs=[],
            code_evidence=[],
        ),
    ]


def _make_transcript() -> list[TranscriptEntry]:
    return [
        TranscriptEntry(
            question_id="q_1",
            order=1,
            cognitive_tier=CognitiveTier.CODE_WALKTHROUGH,
            question_prompt="Walk through verify_token.",
            student_answer="It checks if token is empty.",
            assessment_label=AssessmentLabel.INCOMPLETE,
            comprehension_summary="Noted empty check, missed exception type.",
            code_evidence=_make_reference(),
            followup=TranscriptFollowUp(
                followup_id="q_1_fu_1",
                prompt="Which exception is raised?",
                student_answer="ValueError with Missing token.",
                assessment_label=AssessmentLabel.SUFFICIENT,
                comprehension_summary="Correctly identified ValueError.",
            ),
        )
    ]


def _make_report(
    session_id: str = "sess-123",
    repo_url: str = REPO_URL,
) -> VivaReport:
    return VivaReport(
        session_id=session_id,
        repo_url=repo_url,
        generated_at=NOW,
        overall_summary="Demonstrated partial-to-good comprehension of the sampled functions.",
        rubric=_make_rubric(),
        transcript=_make_transcript(),
        limitations=["Only supported languages were analyzed."],
        human_review_note="Prototype assessment; requires human review.",
    )


def _make_completed_session(
    questions: list[VivaQuestion] | None = None,
    current_question_index: int | None = None,
) -> VivaSession:
    qs = questions if questions is not None else [_make_question(1), _make_question(2), _make_question(3)]
    turns = [
        QuestionTurn(
            question_id=q.question_id,
            main_answer="Explains the function logic.",
            main_input_mode=InputMode.TYPED,
            main_evaluation=_make_evaluation(AnswerType.MAIN, AssessmentLabel.SUFFICIENT, False, None),
        )
        for q in qs
    ]
    idx = (len(qs) - 1) if current_question_index is None else current_question_index
    return VivaSession(
        session_id="sess-123",
        repo_url=REPO_URL,
        status=SessionStatus.COMPLETED,
        created_at=NOW,
        updated_at=NOW,
        analysis_warnings=[],
        questions=qs,
        current_question_index=idx,
        turns=turns,
        report=_make_report(),
    )


# ---------------------------------------------------------------------------
# 1. Valid model construction and serialization
# ---------------------------------------------------------------------------


def test_valid_models_construction_and_json_roundtrip() -> None:
    analysis = RepoAnalysisOutput(
        repo_url=f"{REPO_URL}/",
        default_branch="main",
        supported_languages=["python"],
        unsupported_files_count=4,
        warnings=["Only Python files were parsed."],
        hotspots=[
            CodeHotspot(
                hotspot_id="hs_1",
                file_path="app/auth.py",
                language="python",
                symbol_name="verify_token",
                symbol_type=SymbolType.FUNCTION,
                signature="def verify_token(token: str) -> dict:",
                start_line=14,
                end_line=28,
                snippet="def verify_token(token: str) -> dict:\n    pass",
                line_count=45,
                hotspot_score=0.92,
                hotspot_reasons=["validates token input"],
                suggested_tiers=[CognitiveTier.CODE_WALKTHROUGH, CognitiveTier.EDGE_CASE],
                dependencies=["ValueError"],
            )
        ],
    )
    assert analysis.repo_url == REPO_URL

    session = _make_completed_session()
    dumped = session.model_dump(mode="json")
    assert dumped["status"] == "completed"
    assert len(dumped["report"]["rubric"]) == 4

    json_payload = session.model_dump_json()
    restored = VivaSession.model_validate_json(json_payload)
    assert restored == session


def test_extra_hidden_reasoning_fields_forbidden() -> None:
    with pytest.raises(ValidationError):
        AnswerEvaluation(
            turn_type=AnswerType.MAIN,
            assessment_label=AssessmentLabel.SUFFICIENT,
            comprehension_summary="Clear explanation.",
            needs_followup=False,
            chain_of_thought="secret internal reasoning",
        )


# ---------------------------------------------------------------------------
# 2. Invalid GitHub repository URLs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "http://github.com/owner/repo",
        "https://gitlab.com/owner/repo",
        "https://github.com/owner",
        "https://github.com/owner/repo/extra",
        "https://github.com/owner/repo?tab=readme",
        "https://github.com/owner/repo#readme",
        "https://user:pass@github.com/owner/repo",
        "https://github.com/../repo",
        "https://github.com/owner/..",
        "not-a-url",
    ],
)
def test_invalid_github_repo_urls_rejected(bad_url: str) -> None:
    with pytest.raises(ValidationError):
        RepoAnalysisOutput(repo_url=bad_url)

    with pytest.raises(ValidationError):
        VivaSession(
            session_id="sess-1",
            repo_url=bad_url,
            status=SessionStatus.CREATED,
            created_at=NOW,
            updated_at=NOW,
        )

    with pytest.raises(ValidationError):
        _make_report(repo_url=bad_url)


# ---------------------------------------------------------------------------
# 3. Unsafe relative file paths
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "",
        "   ",
        "/etc/passwd",
        "\\app\\auth.py",
        "../secret.py",
        "app/../../secret.py",
        "./app/auth.py",
        "C:\\repo\\auth.py",
        "C:/repo/auth.py",
        "app/auth.py\x00.txt",
        "app//auth.py",
    ],
)
def test_unsafe_relative_file_paths_rejected(unsafe_path: str) -> None:
    with pytest.raises(ValidationError):
        CodeReference(
            file_path=unsafe_path,
            symbol_name="verify_token",
            start_line=1,
            end_line=5,
        )

    with pytest.raises(ValidationError):
        CodeHotspot(
            hotspot_id="hs_1",
            file_path=unsafe_path,
            language="python",
            symbol_name="verify_token",
            symbol_type=SymbolType.FUNCTION,
            start_line=1,
            end_line=5,
            snippet="pass",
            line_count=10,
            hotspot_score=0.5,
        )


# ---------------------------------------------------------------------------
# 4. Invalid code line ranges
# ---------------------------------------------------------------------------


def test_invalid_code_line_ranges_rejected() -> None:
    # start_line < 1
    with pytest.raises(ValidationError):
        _make_reference(start_line=0, end_line=5)

    # end_line < start_line
    with pytest.raises(ValidationError):
        _make_reference(start_line=10, end_line=5)

    with pytest.raises(ValidationError):
        _make_evidence(start_line=10, end_line=5)

    # end_line > line_count on CodeHotspot
    with pytest.raises(ValidationError):
        CodeHotspot(
            hotspot_id="hs_1",
            file_path="app/auth.py",
            language="python",
            symbol_name="verify_token",
            symbol_type=SymbolType.FUNCTION,
            start_line=10,
            end_line=25,
            snippet="pass",
            line_count=20,
            hotspot_score=0.8,
        )

    # Single-line boundary equality is valid
    single_line = CodeHotspot(
        hotspot_id="hs_1",
        file_path="app/auth.py",
        language="python",
        symbol_name="verify_token",
        symbol_type=SymbolType.FUNCTION,
        start_line=20,
        end_line=20,
        snippet="return True",
        line_count=20,
        hotspot_score=0.8,
    )
    assert single_line.start_line == single_line.end_line == 20


# ---------------------------------------------------------------------------
# 5. Main question ID and order consistency
# ---------------------------------------------------------------------------


def test_main_question_id_and_order_consistency() -> None:
    q = _make_question(order=3)
    assert q.question_id == "q_3"

    with pytest.raises(ValidationError):
        VivaQuestion(
            question_id="q_2",
            order=1,
            cognitive_tier=CognitiveTier.CODE_WALKTHROUGH,
            prompt="Mismatch.",
            evidence=_make_evidence(),
        )

    with pytest.raises(ValidationError):
        VivaQuestion(
            question_id="q_0",
            order=0,
            cognitive_tier=CognitiveTier.CODE_WALKTHROUGH,
            prompt="Zero order.",
            evidence=_make_evidence(),
        )

    with pytest.raises(ValidationError):
        VivaQuestion(
            question_id="q_1_fu_1",
            order=1,
            cognitive_tier=CognitiveTier.CODE_WALKTHROUGH,
            prompt="Follow-up ID in main question.",
            evidence=_make_evidence(),
        )


# ---------------------------------------------------------------------------
# 6. Follow-up ID and parent consistency
# ---------------------------------------------------------------------------


def test_followup_id_and_parent_consistency() -> None:
    fu = _make_followup(parent_question_id="q_2")
    assert fu.followup_id == "q_2_fu_1"

    with pytest.raises(ValidationError):
        FollowUpQuestion(
            followup_id="q_2_fu_1",
            parent_question_id="q_1",
            trigger_reason=FollowUpTriggerReason.VAGUE,
            prompt="Mismatched parent.",
            evidence=_make_evidence(),
        )

    with pytest.raises(ValidationError):
        FollowUpQuestion(
            followup_id="q_1_fu_2",
            parent_question_id="q_1",
            trigger_reason=FollowUpTriggerReason.VAGUE,
            prompt="Second follow-up not allowed.",
            evidence=_make_evidence(),
        )

    with pytest.raises(ValidationError):
        TranscriptEntry(
            question_id="q_1",
            order=1,
            cognitive_tier=CognitiveTier.CODE_WALKTHROUGH,
            question_prompt="Walk through verify_token.",
            student_answer="Checks empty.",
            assessment_label=AssessmentLabel.INCOMPLETE,
            comprehension_summary="Incomplete.",
            code_evidence=_make_reference(),
            followup=TranscriptFollowUp(
                followup_id="q_2_fu_1",
                prompt="Which exception?",
                student_answer="ValueError.",
                assessment_label=AssessmentLabel.SUFFICIENT,
                comprehension_summary="Good.",
            ),
        )


# ---------------------------------------------------------------------------
# 7. Main / follow-up answer ID validation
# ---------------------------------------------------------------------------


def test_submit_answer_request_id_and_text_validation() -> None:
    main_req = SubmitAnswerRequest(
        question_id="q_1",
        answer_type=AnswerType.MAIN,
        answer_text="  Validates token string.  ",
    )
    assert main_req.answer_text == "Validates token string."
    assert main_req.input_mode == InputMode.TYPED

    fu_req = SubmitAnswerRequest(
        question_id="q_1_fu_1",
        answer_type=AnswerType.FOLLOWUP,
        answer_text="Raises ValueError.",
    )
    assert fu_req.question_id == "q_1_fu_1"

    # Main answer with follow-up ID rejected
    with pytest.raises(ValidationError):
        SubmitAnswerRequest(
            question_id="q_1_fu_1",
            answer_type=AnswerType.MAIN,
            answer_text="Some answer.",
        )

    # Follow-up answer with parent main ID rejected
    with pytest.raises(ValidationError):
        SubmitAnswerRequest(
            question_id="q_1",
            answer_type=AnswerType.FOLLOWUP,
            answer_text="Some answer.",
        )

    # Follow-up answer with second follow-up ID rejected
    with pytest.raises(ValidationError):
        SubmitAnswerRequest(
            question_id="q_1_fu_2",
            answer_type=AnswerType.FOLLOWUP,
            answer_text="Some answer.",
        )

    # Whitespace-only and oversized text rejected
    with pytest.raises(ValidationError):
        SubmitAnswerRequest(
            question_id="q_1",
            answer_type=AnswerType.MAIN,
            answer_text="   \n\t ",
        )

    with pytest.raises(ValidationError):
        SubmitAnswerRequest(
            question_id="q_1",
            answer_type=AnswerType.MAIN,
            answer_text="a" * 5001,
        )


# ---------------------------------------------------------------------------
# 8. Follow-up restrictions: no second follow-up
# ---------------------------------------------------------------------------


def test_answer_evaluation_no_second_followup_and_trigger_rules() -> None:
    # Follow-up evaluation cannot request another follow-up
    with pytest.raises(ValidationError):
        _make_evaluation(
            turn_type=AnswerType.FOLLOWUP,
            label=AssessmentLabel.INCOMPLETE,
            needs_followup=True,
            followup_prompt="Can you say more?",
        )

    with pytest.raises(ValidationError):
        _make_evaluation(
            turn_type=AnswerType.FOLLOWUP,
            label=AssessmentLabel.SUFFICIENT,
            needs_followup=False,
            followup_prompt="Unexpected prompt.",
        )

    # Main evaluation can request follow-up only for vague / incomplete / inconsistent
    for non_trigger in (
        AssessmentLabel.SUFFICIENT,
        AssessmentLabel.INCORRECT,
        AssessmentLabel.NOT_ASSESSABLE,
    ):
        with pytest.raises(ValidationError):
            _make_evaluation(
                turn_type=AnswerType.MAIN,
                label=non_trigger,
                needs_followup=True,
                followup_prompt="Should not trigger.",
            )

    # needs_followup=True requires non-empty followup_prompt
    with pytest.raises(ValidationError):
        _make_evaluation(
            turn_type=AnswerType.MAIN,
            label=AssessmentLabel.VAGUE,
            needs_followup=True,
            followup_prompt=None,
        )

    with pytest.raises(ValidationError):
        _make_evaluation(
            turn_type=AnswerType.MAIN,
            label=AssessmentLabel.VAGUE,
            needs_followup=True,
            followup_prompt="   ",
        )

    # needs_followup=False cannot carry followup_prompt
    with pytest.raises(ValidationError):
        _make_evaluation(
            turn_type=AnswerType.MAIN,
            label=AssessmentLabel.INCOMPLETE,
            needs_followup=False,
            followup_prompt="Leftover prompt.",
        )


# ---------------------------------------------------------------------------
# 9. QuestionTurn consistency and main-before-follow-up ordering
# ---------------------------------------------------------------------------


def test_question_turn_consistency_and_ordering() -> None:
    main_eval_needs_fu = _make_evaluation(
        turn_type=AnswerType.MAIN,
        label=AssessmentLabel.INCOMPLETE,
        needs_followup=True,
        followup_prompt="Which exception is raised?",
    )
    fu_question = _make_followup("q_1")
    fu_eval = _make_evaluation(
        turn_type=AnswerType.FOLLOWUP,
        label=AssessmentLabel.SUFFICIENT,
        needs_followup=False,
        followup_prompt=None,
    )

    valid_turn = QuestionTurn(
        question_id="q_1",
        main_answer="Checks empty token.",
        main_input_mode=InputMode.TYPED,
        main_evaluation=main_eval_needs_fu,
        followup=fu_question,
        followup_answer="Raises ValueError.",
        followup_input_mode=InputMode.TYPED,
        followup_evaluation=fu_eval,
    )
    assert valid_turn.followup.followup_id == "q_1_fu_1"

    # main_evaluation without main_answer
    with pytest.raises(ValidationError):
        QuestionTurn(question_id="q_1", main_evaluation=main_eval_needs_fu)

    # main_evaluation with wrong turn_type
    with pytest.raises(ValidationError):
        QuestionTurn(
            question_id="q_1",
            main_answer="answer",
            main_evaluation=fu_eval,
        )

    # followup attached before main_evaluation or when needs_followup=False
    with pytest.raises(ValidationError):
        QuestionTurn(question_id="q_1", followup=fu_question)

    with pytest.raises(ValidationError):
        QuestionTurn(
            question_id="q_1",
            main_answer="Complete answer.",
            main_evaluation=_make_evaluation(AnswerType.MAIN, AssessmentLabel.SUFFICIENT, False, None),
            followup=fu_question,
        )

    # followup_answer without followup question
    with pytest.raises(ValidationError):
        QuestionTurn(
            question_id="q_1",
            main_answer="Checks empty.",
            main_evaluation=main_eval_needs_fu,
            followup_answer="Raises ValueError.",
        )

    # followup_evaluation without followup_answer
    with pytest.raises(ValidationError):
        QuestionTurn(
            question_id="q_1",
            main_answer="Checks empty.",
            main_evaluation=main_eval_needs_fu,
            followup=fu_question,
            followup_evaluation=fu_eval,
        )

    # followup_evaluation with wrong turn_type
    with pytest.raises(ValidationError):
        QuestionTurn(
            question_id="q_1",
            main_answer="Checks empty.",
            main_evaluation=main_eval_needs_fu,
            followup=fu_question,
            followup_answer="Raises ValueError.",
            followup_evaluation=_make_evaluation(AnswerType.MAIN, AssessmentLabel.SUFFICIENT, False, None),
        )


# ---------------------------------------------------------------------------
# 10. Rubric score boundaries (0-4) and insufficient-evidence rules
# ---------------------------------------------------------------------------


def test_rubric_score_boundaries_and_insufficient_evidence_rules() -> None:
    for valid_score in (1, 2, 3, 4):
        item = RubricDimensionScore(
            dimension=RubricDimension.CONCEPTUAL_CLARITY,
            label="Conceptual Clarity",
            score=valid_score,
            insufficient_evidence=False,
            rationale="Demonstrated understanding.",
        )
        assert item.score == valid_score

    zero_item = RubricDimensionScore(
        dimension=RubricDimension.EDGE_CASE_AWARENESS,
        label="Edge-Case Awareness",
        score=0,
        insufficient_evidence=True,
        rationale="Insufficient evidence.",
    )
    assert zero_item.score == 0
    assert zero_item.insufficient_evidence is True

    # score=0 requires insufficient_evidence=True
    with pytest.raises(ValidationError):
        RubricDimensionScore(
            dimension=RubricDimension.EDGE_CASE_AWARENESS,
            label="Edge-Case Awareness",
            score=0,
            insufficient_evidence=False,
            rationale="Wrong flag.",
        )

    # insufficient_evidence=True requires score=0
    with pytest.raises(ValidationError):
        RubricDimensionScore(
            dimension=RubricDimension.EDGE_CASE_AWARENESS,
            label="Edge-Case Awareness",
            score=2,
            insufficient_evidence=True,
            rationale="Conflicting score and flag.",
        )

    # Out-of-bounds scores
    for out_of_range in (-1, 5):
        with pytest.raises(ValidationError):
            RubricDimensionScore(
                dimension=RubricDimension.CONCEPTUAL_CLARITY,
                label="Conceptual Clarity",
                score=out_of_range,
                insufficient_evidence=False,
                rationale="Out of bounds.",
            )


# ---------------------------------------------------------------------------
# 11. Exactly four unique rubric dimensions
# ---------------------------------------------------------------------------


def test_viva_report_requires_four_unique_rubric_dimensions() -> None:
    rubric = _make_rubric()
    assert len(rubric) == 4

    # Only 3 dimensions
    with pytest.raises(ValidationError):
        VivaReport(
            session_id="sess-1",
            repo_url=REPO_URL,
            generated_at=NOW,
            overall_summary="Summary.",
            rubric=rubric[:3],
            transcript=_make_transcript(),
            limitations=["Limited languages."],
            human_review_note="Needs human review.",
        )

    # 4 entries, but one dimension duplicated
    duplicate_rubric = [rubric[0], rubric[1], rubric[2], rubric[0].model_copy()]
    with pytest.raises(ValidationError):
        VivaReport(
            session_id="sess-1",
            repo_url=REPO_URL,
            generated_at=NOW,
            overall_summary="Summary.",
            rubric=duplicate_rubric,
            transcript=_make_transcript(),
            limitations=["Limited languages."],
            human_review_note="Needs human review.",
        )


# ---------------------------------------------------------------------------
# 12. Session invariants, duplicate questions, turn ordering, edge case
# ---------------------------------------------------------------------------


def test_session_invariants_duplicate_questions_and_turn_ordering() -> None:
    q1 = _make_question(1)
    q2 = _make_question(2)

    # Duplicate question_id rejected
    with pytest.raises(ValidationError):
        VivaSession(
            session_id="sess-1",
            repo_url=REPO_URL,
            status=SessionStatus.IN_PROGRESS,
            created_at=NOW,
            updated_at=NOW,
            questions=[q1, q1.model_copy()],
            current_question_index=0,
        )

    # More turns than questions rejected
    t1 = QuestionTurn(
        question_id="q_1",
        main_answer="Ans 1.",
        main_evaluation=_make_evaluation(),
    )
    t2 = QuestionTurn(
        question_id="q_2",
        main_answer="Ans 2.",
        main_evaluation=_make_evaluation(),
    )
    with pytest.raises(ValidationError):
        VivaSession(
            session_id="sess-1",
            repo_url=REPO_URL,
            status=SessionStatus.IN_PROGRESS,
            created_at=NOW,
            updated_at=NOW,
            questions=[q1],
            current_question_index=0,
            turns=[t1, t2],
        )

    # Out-of-order turn rejected
    with pytest.raises(ValidationError):
        VivaSession(
            session_id="sess-1",
            repo_url=REPO_URL,
            status=SessionStatus.IN_PROGRESS,
            created_at=NOW,
            updated_at=NOW,
            questions=[q1, q2],
            current_question_index=0,
            turns=[t2],
        )

    # awaiting_followup without pending FollowUpQuestion rejected
    with pytest.raises(ValidationError):
        VivaSession(
            session_id="sess-1",
            repo_url=REPO_URL,
            status=SessionStatus.AWAITING_FOLLOWUP,
            created_at=NOW,
            updated_at=NOW,
            questions=[q1, q2],
            current_question_index=0,
            turns=[t1],
        )


def test_completed_session_current_question_index_equals_len_questions_rejected() -> None:
    """Edge case: API_CONTRACT.md specifies current_question_index in 0..len(questions)-1."""
    questions = [_make_question(1), _make_question(2), _make_question(3)]
    # Valid completed session keeps index at len(questions) - 1 == 2
    valid_completed = _make_completed_session(questions=questions, current_question_index=2)
    assert valid_completed.current_question_index == len(questions) - 1

    # Index == len(questions) is rejected by VivaSession bounds check
    with pytest.raises(ValidationError):
        _make_completed_session(questions=questions, current_question_index=len(questions))


# ---------------------------------------------------------------------------
# 13. Completed session must have a matching report
# ---------------------------------------------------------------------------


def test_completed_session_report_rules() -> None:
    q1 = _make_question(1)
    t1 = QuestionTurn(
        question_id="q_1",
        main_answer="Explains verify_token.",
        main_evaluation=_make_evaluation(),
    )

    # Completed session without report rejected
    with pytest.raises(ValidationError):
        VivaSession(
            session_id="sess-123",
            repo_url=REPO_URL,
            status=SessionStatus.COMPLETED,
            created_at=NOW,
            updated_at=NOW,
            questions=[q1],
            current_question_index=0,
            turns=[t1],
            report=None,
        )

    # Non-completed session with report rejected
    for non_completed in (
        SessionStatus.CREATED,
        SessionStatus.IN_PROGRESS,
        SessionStatus.INSUFFICIENT_EVIDENCE,
        SessionStatus.FAILED,
    ):
        with pytest.raises(ValidationError):
            VivaSession(
                session_id="sess-123",
                repo_url=REPO_URL,
                status=non_completed,
                created_at=NOW,
                updated_at=NOW,
                questions=[q1] if non_completed == SessionStatus.IN_PROGRESS else [],
                current_question_index=0,
                report=_make_report(session_id="sess-123"),
            )

    # Mismatched report.session_id rejected
    with pytest.raises(ValidationError):
        VivaSession(
            session_id="sess-123",
            repo_url=REPO_URL,
            status=SessionStatus.COMPLETED,
            created_at=NOW,
            updated_at=NOW,
            questions=[q1],
            current_question_index=0,
            turns=[t1],
            report=_make_report(session_id="other-session"),
        )

    # Mismatched report.repo_url rejected
    with pytest.raises(ValidationError):
        VivaSession(
            session_id="sess-123",
            repo_url=REPO_URL,
            status=SessionStatus.COMPLETED,
            created_at=NOW,
            updated_at=NOW,
            questions=[q1],
            current_question_index=0,
            turns=[t1],
            report=_make_report(repo_url="https://github.com/example-team/different-app"),
        )


# ---------------------------------------------------------------------------
# 14. Strict integer validation: booleans and numeric strings separately
# ---------------------------------------------------------------------------


def test_strict_int_rejects_booleans() -> None:
    with pytest.raises(ValidationError):
        CodeHotspot(
            hotspot_id="hs_1",
            file_path="app/auth.py",
            language="python",
            symbol_name="verify_token",
            symbol_type=SymbolType.FUNCTION,
            start_line=True,
            end_line=2,
            snippet="pass",
            line_count=10,
            hotspot_score=0.5,
        )

    with pytest.raises(ValidationError):
        RubricDimensionScore(
            dimension=RubricDimension.CONCEPTUAL_CLARITY,
            label="Conceptual Clarity",
            score=True,
            insufficient_evidence=False,
            rationale="Boolean should not coerce to 1.",
        )

    with pytest.raises(ValidationError):
        VivaQuestion(
            question_id="q_1",
            order=True,
            cognitive_tier=CognitiveTier.CODE_WALKTHROUGH,
            prompt="Boolean order should fail.",
            evidence=_make_evidence(),
        )


def test_strict_int_rejects_numeric_strings() -> None:
    with pytest.raises(ValidationError):
        RubricDimensionScore(
            dimension=RubricDimension.CONCEPTUAL_CLARITY,
            label="Conceptual Clarity",
            score="3",
            insufficient_evidence=False,
            rationale="Numeric string should not coerce under StrictInt.",
        )

    with pytest.raises(ValidationError):
        CodeHotspot(
            hotspot_id="hs_1",
            file_path="app/auth.py",
            language="python",
            symbol_name="verify_token",
            symbol_type=SymbolType.FUNCTION,
            start_line="14",
            end_line=28,
            snippet="pass",
            line_count=45,
            hotspot_score=0.8,
        )
