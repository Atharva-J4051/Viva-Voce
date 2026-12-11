"""Comprehensive unit tests for VivaSessionEngine state machine and progression."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services.viva.models import (
    AnswerType,
    AssessmentLabel,
    CodeHotspot,
    CodeReference,
    CognitiveTier,
    FollowUpQuestion,
    QuestionTurn,
    RepoAnalysisOutput,
    RubricDimension,
    RubricDimensionScore,
    SessionStatus,
    SubmitAnswerRequest,
    SymbolType,
    TranscriptEntry,
    VivaQuestion,
    VivaReport,
    VivaSession,
)
from app.services.viva.session_engine import (
    AnswerValidationError,
    InMemorySessionStore,
    InvalidSessionStateError,
    ReportNotReadyError,
    SessionEngineError,
    SessionNotFoundError,
    VivaSessionEngine,
)

REPO_URL = "https://github.com/example-team/sample-app"


def _make_analysis(hotspot_count: int = 3) -> RepoAnalysisOutput:
    specs = [
        (
            "hs_1",
            "app/auth.py",
            "verify_token",
            14,
            17,
            "def verify_token(token: str) -> dict:\n    if not token:\n        raise ValueError('Missing token')\n    return {'sub': token}",
            CognitiveTier.CODE_WALKTHROUGH,
        ),
        (
            "hs_2",
            "app/service.py",
            "process_order",
            10,
            13,
            "def process_order(order: dict) -> bool:\n    if 'id' not in order:\n        return False\n    return save_order(order)",
            CognitiveTier.DESIGN_RATIONALE,
        ),
        (
            "hs_3",
            "app/validator.py",
            "parse_limit",
            5,
            8,
            "def parse_limit(raw: str) -> int:\n    value = int(raw)\n    if value < 1:\n        raise ValueError('Too small')\n    return value",
            CognitiveTier.EDGE_CASE,
        ),
    ]
    hotspots = [
        CodeHotspot(
            hotspot_id=hs_id,
            file_path=file_path,
            language="python",
            symbol_name=symbol,
            symbol_type=SymbolType.FUNCTION,
            start_line=start,
            end_line=end,
            snippet=snippet,
            line_count=40,
            hotspot_score=0.9 - i * 0.05,
            hotspot_reasons=[f"core logic in {symbol}"],
            suggested_tiers=[tier],
        )
        for i, (hs_id, file_path, symbol, start, end, snippet, tier) in enumerate(specs[:hotspot_count])
    ]
    return RepoAnalysisOutput(
        repo_url=REPO_URL,
        default_branch="main",
        supported_languages=["python"],
        hotspots=hotspots,
    )


class SpySessionStore(InMemorySessionStore):
    """Records every status saved across the session lifecycle."""

    def __init__(self) -> None:
        super().__init__()
        self.status_history: list[SessionStatus] = []

    def save(self, session: VivaSession, analysis: RepoAnalysisOutput | None = None) -> None:
        self.status_history.append(session.status)
        super().save(session, analysis)


class ScriptedEvaluatorLLM:
    """Returns scripted evaluations keyed by call order."""

    def __init__(self, responses: list[dict[str, Any]]) -> None:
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
    ) -> dict[str, Any]:
        self.calls.append(
            {
                "question_id": question.question_id,
                "turn_type": turn_type,
                "main_answer": main_answer,
                "followup_question": followup_question,
            }
        )
        return self.responses.pop(0)


class StubReportBuilder:
    """Captures transcript/turns passed on completion and returns a valid VivaReport."""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def build_report(
        self,
        *,
        session_id: str,
        repo_url: str,
        questions: list[VivaQuestion],
        turns: list[QuestionTurn],
        transcript: list[TranscriptEntry],
        analysis_warnings: list[str],
    ) -> VivaReport:
        self.calls.append(
            {
                "session_id": session_id,
                "repo_url": repo_url,
                "questions": questions,
                "turns": turns,
                "transcript": transcript,
                "analysis_warnings": analysis_warnings,
            }
        )
        ref = CodeReference(
            file_path=questions[0].evidence.file_path,
            symbol_name=questions[0].evidence.symbol_name,
            start_line=questions[0].evidence.start_line,
            end_line=questions[0].evidence.end_line,
        )
        return VivaReport(
            session_id=session_id,
            repo_url=repo_url,
            generated_at=datetime.now(timezone.utc),
            overall_summary="Stubbed summary from injected report builder.",
            rubric=[
                RubricDimensionScore(
                    dimension=dim,
                    label=dim.value.replace("_", " ").title(),
                    score=3,
                    insufficient_evidence=False,
                    rationale="Evaluated from transcript.",
                    transcript_refs=[entry.question_id for entry in transcript],
                    code_evidence=[ref],
                )
                for dim in RubricDimension
            ],
            transcript=transcript,
            limitations=["Prototype assessment."],
            human_review_note="Requires human review.",
        )


def _eval_payload(
    turn_type: str,
    label: str,
    *,
    needs_followup: bool = False,
    followup_prompt: str | None = None,
) -> dict[str, Any]:
    return {
        "turn_type": turn_type,
        "assessment_label": label,
        "comprehension_summary": f"Evaluated as {label}.",
        "matched_concepts": ["concept"] if label == "sufficient" else [],
        "missing_or_inconsistent_points": [] if label == "sufficient" else ["gap"],
        "needs_followup": needs_followup,
        "followup_prompt": followup_prompt,
    }


def test_session_creation_records_created_then_in_progress() -> None:
    store = SpySessionStore()
    engine = VivaSessionEngine(store=store)

    session = engine.create_session(_make_analysis(3), session_id="sess-1")

    assert store.status_history == [SessionStatus.CREATED, SessionStatus.IN_PROGRESS]
    assert session.status == SessionStatus.IN_PROGRESS
    assert len(session.questions) == 3
    assert session.current_question_index == 0
    assert session.report is None
    active = engine.get_active_prompt("sess-1")
    assert isinstance(active, VivaQuestion)
    assert active.question_id == "q_1"


def test_session_creation_insufficient_evidence_and_failed_states() -> None:
    store = SpySessionStore()
    engine = VivaSessionEngine(store=store)

    insufficient = engine.create_session(_make_analysis(2), session_id="sess-low")
    assert store.status_history == [SessionStatus.CREATED, SessionStatus.INSUFFICIENT_EVIDENCE]
    assert insufficient.status == SessionStatus.INSUFFICIENT_EVIDENCE
    assert insufficient.questions == []
    assert engine.get_active_prompt("sess-low") is None

    with pytest.raises(InvalidSessionStateError):
        engine.submit_answer(
            "sess-low",
            {"question_id": "q_1", "answer_type": "main", "answer_text": "Attempt"},
        )

    # Trigger FAILED during creation (invalid min_questions triggers planner ValueError)
    failed_create = engine.create_session(_make_analysis(3), session_id="sess-err", min_questions=0)
    assert failed_create.status == SessionStatus.FAILED

    # Transition an active session to FAILED explicitly
    active_sess = engine.create_session(_make_analysis(3), session_id="sess-active")
    assert active_sess.status == SessionStatus.IN_PROGRESS
    marked_failed = engine.mark_failed("sess-active", "Downstream error")
    assert marked_failed.status == SessionStatus.FAILED
    assert "Downstream error" in marked_failed.analysis_warnings

    with pytest.raises(InvalidSessionStateError):
        engine.submit_answer(
            "sess-active",
            {"question_id": "q_1", "answer_type": "main", "answer_text": "Attempt"},
        )


def test_full_session_progression_with_followups_transcript_and_report() -> None:
    # Q1: incomplete -> triggers q_1_fu_1 -> followup sufficient -> advances to Q2
    # Q2: sufficient -> advances directly to Q3
    # Q3: vague -> triggers q_3_fu_1 (session must NOT complete before followup!) -> followup sufficient -> completed
    evaluator_llm = ScriptedEvaluatorLLM(
        [
            _eval_payload(
                "main",
                "incomplete",
                needs_followup=True,
                followup_prompt="Which exception does verify_token raise?",
            ),
            _eval_payload("followup", "sufficient"),
            _eval_payload("main", "sufficient"),
            _eval_payload(
                "main",
                "vague",
                needs_followup=True,
                followup_prompt="What boundary condition triggers ValueError in parse_limit?",
            ),
            _eval_payload("followup", "sufficient"),
        ]
    )
    report_builder = StubReportBuilder()
    engine = VivaSessionEngine(evaluator_llm=evaluator_llm, report_builder=report_builder)

    session = engine.create_session(_make_analysis(3), session_id="sess-full")

    # Report not ready before completion
    with pytest.raises(ReportNotReadyError) as exc_info:
        engine.get_report("sess-full")
    assert exc_info.value.status_code == 409
    assert exc_info.value.code == "REPORT_NOT_READY"

    # Q1 main (incomplete -> awaiting_followup)
    out1 = engine.submit_answer(
        "sess-full",
        {"question_id": "q_1", "answer_type": "main", "answer_text": "Checks empty token."},
    )
    assert out1.session.status == SessionStatus.AWAITING_FOLLOWUP
    assert out1.session.current_question_index == 0
    assert out1.next_followup is not None
    assert out1.next_followup.followup_id == "q_1_fu_1"
    assert out1.next_main_question is None
    assert isinstance(engine.get_active_prompt("sess-full"), FollowUpQuestion)

    # Q1 follow-up -> advances to Q2
    out1_fu = engine.submit_answer(
        "sess-full",
        {"question_id": "q_1_fu_1", "answer_type": "followup", "answer_text": "Raises ValueError."},
    )
    assert out1_fu.session.status == SessionStatus.IN_PROGRESS
    assert out1_fu.session.current_question_index == 1
    assert out1_fu.next_main_question is not None
    assert out1_fu.next_main_question.question_id == "q_2"
    assert out1_fu.next_followup is None

    # Q2 main (sufficient -> advances directly to Q3)
    out2 = engine.submit_answer(
        "sess-full",
        {"question_id": "q_2", "answer_type": "main", "answer_text": "Checks order id then saves."},
    )
    assert out2.session.status == SessionStatus.IN_PROGRESS
    assert out2.session.current_question_index == 2
    assert out2.next_main_question is not None
    assert out2.next_main_question.question_id == "q_3"

    # Q3 main (vague -> must wait for follow-up before completing!)
    out3 = engine.submit_answer(
        "sess-full",
        {"question_id": "q_3", "answer_type": "main", "answer_text": "It checks the number."},
    )
    assert out3.session.status == SessionStatus.AWAITING_FOLLOWUP
    assert out3.session.report is None
    assert out3.next_followup is not None
    assert out3.next_followup.followup_id == "q_3_fu_1"
    assert report_builder.calls == []

    # Q3 follow-up -> completes session and builds report
    out3_fu = engine.submit_answer(
        "sess-full",
        {"question_id": "q_3_fu_1", "answer_type": "followup", "answer_text": "Raises ValueError if < 1."},
    )
    assert out3_fu.session.status == SessionStatus.COMPLETED
    assert out3_fu.session.current_question_index == 2
    assert out3_fu.next_main_question is None
    assert out3_fu.next_followup is None
    assert out3_fu.session.report is not None

    report = engine.get_report("sess-full")
    assert report.session_id == "sess-full"
    assert len(report_builder.calls) == 1

    # Transcript preserves all answers, evaluations, follow-ups, and code evidence
    transcript = engine.get_transcript("sess-full")
    assert [entry.question_id for entry in transcript] == ["q_1", "q_2", "q_3"]
    assert transcript[0].student_answer == "Checks empty token."
    assert transcript[0].assessment_label == AssessmentLabel.INCOMPLETE
    assert transcript[0].followup is not None
    assert transcript[0].followup.followup_id == "q_1_fu_1"
    assert transcript[0].followup.student_answer == "Raises ValueError."
    assert transcript[0].code_evidence.file_path == "app/auth.py"
    assert transcript[1].followup is None
    assert transcript[2].followup is not None
    assert transcript[2].followup.followup_id == "q_3_fu_1"


def test_direct_advancement_for_sufficient_incorrect_and_not_assessable_and_no_second_followup() -> None:
    # Q1: inconsistent -> triggers q_1_fu_1 -> follow-up where LLM illegally asks for 2nd follow-up
    #     (evaluator rejects & falls back to needs_followup=False, advancing directly to Q2!)
    # Q2: incorrect -> advances directly to Q3
    # Q3: not_assessable -> completes session
    evaluator_llm = ScriptedEvaluatorLLM(
        [
            _eval_payload(
                "main",
                "inconsistent",
                needs_followup=True,
                followup_prompt="Check lines 15-16 again.",
            ),
            _eval_payload(
                "followup",
                "incomplete",
                needs_followup=True,
                followup_prompt="Illegal second followup.",
            ),
            _eval_payload(
                "followup",
                "incomplete",
                needs_followup=True,
                followup_prompt="Still illegal second followup.",
            ),
            _eval_payload("main", "incorrect"),
            _eval_payload("main", "not_assessable"),
        ]
    )
    engine = VivaSessionEngine(evaluator_llm=evaluator_llm, report_builder=StubReportBuilder())
    engine.create_session(_make_analysis(3), session_id="sess-direct")

    o1 = engine.submit_answer("sess-direct", {"question_id": "q_1", "answer_type": "main", "answer_text": "Returns None."})
    assert o1.session.status == SessionStatus.AWAITING_FOLLOWUP

    o1_fu = engine.submit_answer("sess-direct", {"question_id": "q_1_fu_1", "answer_type": "followup", "answer_text": "Still unsure."})
    assert o1_fu.session.status == SessionStatus.IN_PROGRESS
    assert o1_fu.session.current_question_index == 1
    assert o1_fu.next_followup is None
    assert o1_fu.evaluation.needs_followup is False

    o2 = engine.submit_answer("sess-direct", {"question_id": "q_2", "answer_type": "main", "answer_text": "It sorts orders."})
    assert o2.session.status == SessionStatus.IN_PROGRESS
    assert o2.session.current_question_index == 2

    o3 = engine.submit_answer("sess-direct", {"question_id": "q_3", "answer_type": "main", "answer_text": "I don't know."})
    assert o3.session.status == SessionStatus.COMPLETED


def test_invalid_session_ids_question_ids_answer_types_and_state_submissions_rejected() -> None:
    evaluator_llm = ScriptedEvaluatorLLM(
        [
            _eval_payload("main", "incomplete", needs_followup=True, followup_prompt="Clarify exception?"),
            _eval_payload("followup", "sufficient"),
            _eval_payload("main", "sufficient"),
            _eval_payload("main", "sufficient"),
        ]
    )
    engine = VivaSessionEngine(evaluator_llm=evaluator_llm, report_builder=StubReportBuilder())
    engine.create_session(_make_analysis(3), session_id="sess-val")

    # Unknown session ID -> 404
    with pytest.raises(SessionNotFoundError) as not_found:
        engine.submit_answer("missing-id", {"question_id": "q_1", "answer_type": "main", "answer_text": "Answer"})
    assert not_found.value.status_code == 404
    assert not_found.value.code == "SESSION_NOT_FOUND"

    # Empty answer_text -> 422
    with pytest.raises(AnswerValidationError) as empty_err:
        engine.submit_answer("sess-val", {"question_id": "q_1", "answer_type": "main", "answer_text": "   "})
    assert empty_err.value.status_code == 422

    # Wrong answer_type while in_progress -> 409
    with pytest.raises(InvalidSessionStateError):
        engine.submit_answer("sess-val", {"question_id": "q_1_fu_1", "answer_type": "followup", "answer_text": "Answer"})

    # Wrong question_id while in_progress -> 409
    with pytest.raises(InvalidSessionStateError):
        engine.submit_answer("sess-val", {"question_id": "q_2", "answer_type": "main", "answer_text": "Answer"})

    # Trigger awaiting_followup
    engine.submit_answer("sess-val", {"question_id": "q_1", "answer_type": "main", "answer_text": "Partial answer."})

    # Submitting main while awaiting_followup -> 409
    with pytest.raises(InvalidSessionStateError):
        engine.submit_answer("sess-val", {"question_id": "q_2", "answer_type": "main", "answer_text": "Skipping ahead."})

    # Submitting parent question_id 'q_1' as followup -> 409 (must be q_1_fu_1)
    with pytest.raises(InvalidSessionStateError):
        engine.submit_answer("sess-val", {"question_id": "q_1", "answer_type": "followup", "answer_text": "Raises ValueError."})

    # Submitting second follow-up ID 'q_1_fu_2' -> 409
    with pytest.raises(InvalidSessionStateError):
        engine.submit_answer("sess-val", {"question_id": "q_1_fu_2", "answer_type": "followup", "answer_text": "Raises ValueError."})

    # Complete remaining turns
    engine.submit_answer("sess-val", {"question_id": "q_1_fu_1", "answer_type": "followup", "answer_text": "Raises ValueError."})
    engine.submit_answer("sess-val", {"question_id": "q_2", "answer_type": "main", "answer_text": "Checks order id."})
    engine.submit_answer("sess-val", {"question_id": "q_3", "answer_type": "main", "answer_text": "Validates >= 1."})

    # Submitting to completed session -> 409
    with pytest.raises(InvalidSessionStateError):
        engine.submit_answer(
            "sess-val",
            SubmitAnswerRequest(question_id="q_3", answer_type=AnswerType.MAIN, answer_text="Duplicate."),
        )

    # Cannot mark completed session as failed -> 409
    with pytest.raises(InvalidSessionStateError):
        engine.mark_failed("sess-val")


def test_duplicate_turn_in_store_rejected_and_missing_report_builder_raises() -> None:
    store = SpySessionStore()
    engine = VivaSessionEngine(store=store, report_builder=None)
    session = engine.create_session(_make_analysis(3), session_id="sess-nobuilder")

    # Simulate corrupted/duplicate turn already recorded for current_question_index=0
    dup_turn = QuestionTurn(
        question_id="q_1",
        main_answer="Already answered.",
    )
    corrupted = session.model_copy(update={"turns": [dup_turn]})
    store.save(corrupted)
    with pytest.raises(InvalidSessionStateError, match="already been answered"):
        engine.submit_answer("sess-nobuilder", {"question_id": "q_1", "answer_type": "main", "answer_text": "Again."})

    # Reset cleanly and finish all 3 questions without report_builder -> raises clear error
    clean_engine = VivaSessionEngine(report_builder=None)
    clean_engine.create_session(_make_analysis(3), session_id="sess-nobuilder-2")
    clean_engine.submit_answer("sess-nobuilder-2", {"question_id": "q_1", "answer_type": "main", "answer_text": "A1"})
    clean_engine.submit_answer("sess-nobuilder-2", {"question_id": "q_2", "answer_type": "main", "answer_text": "A2"})
    with pytest.raises(SessionEngineError, match="report_builder"):
        clean_engine.submit_answer("sess-nobuilder-2", {"question_id": "q_3", "answer_type": "main", "answer_text": "A3"})


def test_default_session_engine_construction_completes_session_and_preserves_builder_errors() -> None:
    # Constructing VivaSessionEngine() with no arguments uses default VivaReportBuilder
    engine = VivaSessionEngine()
    session = engine.create_session(_make_analysis(3), session_id="sess-default")
    assert session.status == SessionStatus.IN_PROGRESS

    for q in session.questions:
        outcome = engine.submit_answer(
            "sess-default",
            {"question_id": q.question_id, "answer_type": "main", "answer_text": "Explains implementation."},
        )

    assert outcome.session.status == SessionStatus.COMPLETED
    report = engine.get_report("sess-default")
    assert report.session_id == "sess-default"
    assert len(report.rubric) == 4
    assert len(report.transcript) == 3

    # Genuine report-generation failures from a custom builder still propagate without marking completed
    class FailingReportBuilder:
        def build_report(self, **kwargs: Any) -> VivaReport:
            raise RuntimeError("Report generation failed")

    failing_engine = VivaSessionEngine(report_builder=FailingReportBuilder())
    failing_engine.create_session(_make_analysis(3), session_id="sess-fail-report")
    failing_engine.submit_answer("sess-fail-report", {"question_id": "q_1", "answer_type": "main", "answer_text": "A1"})
    failing_engine.submit_answer("sess-fail-report", {"question_id": "q_2", "answer_type": "main", "answer_text": "A2"})
    with pytest.raises(RuntimeError, match="Report generation failed"):
        failing_engine.submit_answer("sess-fail-report", {"question_id": "q_3", "answer_type": "main", "answer_text": "A3"})
    assert failing_engine.get_session("sess-fail-report").status == SessionStatus.IN_PROGRESS


@pytest.mark.parametrize(
    ("label", "expects_followup"),
    [
        ("sufficient", False),
        ("incorrect", False),
        ("not_assessable", False),
        ("incomplete", True),
        ("vague", True),
        ("inconsistent", True),
    ],
)
def test_all_six_assessment_labels_and_mandatory_followup_enforcement(
    label: str,
    expects_followup: bool,
) -> None:
    # Even when evaluator LLM returns needs_followup=False for incomplete/vague/inconsistent,
    # session_engine enforces one targeted follow-up and preserves evaluator details.
    responses = [
        {
            "turn_type": "main",
            "assessment_label": label,
            "comprehension_summary": f"Original summary for {label}.",
            "matched_concepts": ["checked token"] if label != "not_assessable" else [],
            "missing_or_inconsistent_points": ["missing exception type"] if expects_followup else [],
            "needs_followup": False,
            "followup_prompt": None,
        }
    ]
    if expects_followup:
        # Follow-up evaluation also returns 'incomplete' -> must still advance with NO 2nd follow-up
        responses.append(_eval_payload("followup", "incomplete"))

    evaluator_llm = ScriptedEvaluatorLLM(responses)
    engine = VivaSessionEngine(evaluator_llm=evaluator_llm)
    engine.create_session(_make_analysis(3), session_id=f"sess-{label}")

    out1 = engine.submit_answer(
        f"sess-{label}",
        {"question_id": "q_1", "answer_type": "main", "answer_text": "Student main response."},
    )

    assert out1.evaluation.assessment_label == AssessmentLabel(label)
    assert out1.evaluation.comprehension_summary == f"Original summary for {label}."

    if expects_followup:
        assert out1.session.status == SessionStatus.AWAITING_FOLLOWUP
        assert out1.session.current_question_index == 0
        assert out1.next_followup is not None
        assert out1.next_followup.followup_id == "q_1_fu_1"
        assert "missing exception type" in out1.next_followup.prompt
        assert out1.session.turns[0].main_evaluation is not None
        assert out1.session.turns[0].main_evaluation.missing_or_inconsistent_points == ["missing exception type"]

        out_fu = engine.submit_answer(
            f"sess-{label}",
            {"question_id": "q_1_fu_1", "answer_type": "followup", "answer_text": "Follow-up response."},
        )
        assert out_fu.session.status == SessionStatus.IN_PROGRESS
        assert out_fu.session.current_question_index == 1
        assert out_fu.next_followup is None
        assert out_fu.next_main_question is not None
        assert out_fu.next_main_question.question_id == "q_2"
        assert out_fu.evaluation.needs_followup is False
        transcript = engine.get_transcript(f"sess-{label}")
        assert transcript[0].comprehension_summary == f"Original summary for {label}."
        assert transcript[0].followup is not None
        assert transcript[0].followup.followup_id == "q_1_fu_1"
    else:
        assert out1.session.status == SessionStatus.IN_PROGRESS
        assert out1.session.current_question_index == 1
        assert out1.next_followup is None
        assert out1.next_main_question is not None
        assert out1.next_main_question.question_id == "q_2"
