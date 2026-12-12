"""Comprehensive unit tests for VivaReportBuilder and build_viva_report."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services.viva.models import (
    AnswerEvaluation,
    AnswerType,
    AssessmentLabel,
    CodeEvidence,
    CodeHotspot,
    CognitiveTier,
    FollowUpQuestion,
    FollowUpTriggerReason,
    InputMode,
    QuestionTurn,
    RepoAnalysisOutput,
    RubricDimension,
    SessionStatus,
    SymbolType,
    TranscriptEntry,
    VivaQuestion,
    VivaReport,
)
from app.services.viva.report_builder import VivaReportBuilder, build_viva_report
from app.services.viva.session_engine import VivaSessionEngine

REPO_URL = "https://github.com/example-team/sample-app"


def _make_questions() -> list[VivaQuestion]:
    specs = [
        (
            1,
            "hs_1",
            "app/auth.py",
            "verify_token",
            14,
            17,
            "def verify_token(token: str) -> dict:\n    if not token:\n        raise ValueError('Missing token')\n    return {'sub': token}",
            CognitiveTier.CODE_WALKTHROUGH,
        ),
        (
            2,
            "hs_2",
            "app/service.py",
            "process_order",
            10,
            13,
            "def process_order(order: dict) -> bool:\n    if 'id' not in order:\n        return False\n    return save_order(order)",
            CognitiveTier.DESIGN_RATIONALE,
        ),
        (
            3,
            "hs_3",
            "app/validator.py",
            "parse_limit",
            5,
            8,
            "def parse_limit(raw: str) -> int:\n    value = int(raw)\n    if value < 1:\n        raise ValueError('Too small')\n    return value",
            CognitiveTier.EDGE_CASE,
        ),
    ]
    return [
        VivaQuestion(
            question_id=f"q_{order}",
            order=order,
            cognitive_tier=tier,
            prompt=f"Question {order} on {symbol}.",
            evidence=CodeEvidence(
                hotspot_id=hs_id,
                file_path=path,
                symbol_name=symbol,
                start_line=start,
                end_line=end,
                snippet=snippet,
            ),
            expected_concepts=[f"explains {symbol}"],
        )
        for order, hs_id, path, symbol, start, end, snippet, tier in specs
    ]


def _make_turns(questions: list[VivaQuestion], *, all_not_assessable: bool = False) -> list[QuestionTurn]:
    if all_not_assessable:
        return [
            QuestionTurn(
                question_id=q.question_id,
                main_answer="I don't know.",
                main_input_mode=InputMode.TYPED,
                main_evaluation=AnswerEvaluation(
                    turn_type=AnswerType.MAIN,
                    assessment_label=AssessmentLabel.NOT_ASSESSABLE,
                    comprehension_summary="Student did not provide an assessable explanation.",
                    needs_followup=False,
                ),
            )
            for q in questions
        ]

    # Q1: incomplete -> followup sufficient (score 3)
    # Q2: sufficient (score 4)
    # Q3: not_assessable -> insufficient_evidence on edge_case_awareness (score 0)
    return [
        QuestionTurn(
            question_id="q_1",
            main_answer="Checks empty token.",
            main_input_mode=InputMode.TYPED,
            main_evaluation=AnswerEvaluation(
                turn_type=AnswerType.MAIN,
                assessment_label=AssessmentLabel.INCOMPLETE,
                comprehension_summary="Noted empty check.",
                needs_followup=True,
                followup_prompt="Which exception is raised?",
            ),
            followup=FollowUpQuestion(
                followup_id="q_1_fu_1",
                parent_question_id="q_1",
                trigger_reason=FollowUpTriggerReason.INCOMPLETE,
                prompt="Which exception is raised?",
                evidence=questions[0].evidence,
            ),
            followup_answer="Raises ValueError and returns dict when valid.",
            followup_input_mode=InputMode.TYPED,
            followup_evaluation=AnswerEvaluation(
                turn_type=AnswerType.FOLLOWUP,
                assessment_label=AssessmentLabel.SUFFICIENT,
                comprehension_summary="Identified ValueError and dict return.",
                needs_followup=False,
            ),
        ),
        QuestionTurn(
            question_id="q_2",
            main_answer="Validates order key before calling save_order.",
            main_input_mode=InputMode.TYPED,
            main_evaluation=AnswerEvaluation(
                turn_type=AnswerType.MAIN,
                assessment_label=AssessmentLabel.SUFFICIENT,
                comprehension_summary="Explained validation-before-save structure.",
                needs_followup=False,
            ),
        ),
        QuestionTurn(
            question_id="q_3",
            main_answer="I am not sure about parse_limit.",
            main_input_mode=InputMode.TYPED,
            main_evaluation=AnswerEvaluation(
                turn_type=AnswerType.MAIN,
                assessment_label=AssessmentLabel.NOT_ASSESSABLE,
                comprehension_summary="No assessable explanation provided.",
                needs_followup=False,
            ),
        ),
    ]


class StubReportLLM:
    """Controllable fake LLM returning scripted report assessments."""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []

    def generate_report_assessment(
        self,
        *,
        session_id: str,
        repo_url: str,
        questions: list[VivaQuestion],
        turns: list[QuestionTurn],
        transcript: list[TranscriptEntry],
        previous_errors: list[str] | None = None,
    ) -> Any:
        self.calls.append(
            {
                "session_id": session_id,
                "repo_url": repo_url,
                "previous_errors": previous_errors,
            }
        )
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _valid_llm_assessment(questions: list[VivaQuestion]) -> dict[str, Any]:
    ref1 = {
        "file_path": questions[0].evidence.file_path,
        "symbol_name": questions[0].evidence.symbol_name,
        "start_line": questions[0].evidence.start_line,
        "end_line": questions[0].evidence.end_line,
    }
    ref2 = {
        "file_path": questions[1].evidence.file_path,
        "symbol_name": questions[1].evidence.symbol_name,
        "start_line": questions[1].evidence.start_line,
        "end_line": questions[1].evidence.end_line,
    }
    return {
        "overall_summary": "For example-team/sample-app, the student demonstrated clear comprehension of token and order checks.",
        "rubric": [
            {
                "dimension": "conceptual_clarity",
                "label": "Conceptual Clarity",
                "score": 3,
                "insufficient_evidence": False,
                "rationale": "Explained verify_token and process_order roles clearly after follow-up.",
                "transcript_refs": ["q_1", "q_1_fu_1", "q_2"],
                "code_evidence": [ref1, ref2],
            },
            {
                "dimension": "architectural_reasoning",
                "label": "Architectural Reasoning",
                "score": 4,
                "insufficient_evidence": False,
                "rationale": "Accurately explained separation between check and persistence in process_order.",
                "transcript_refs": ["q_2"],
                "code_evidence": [ref2],
            },
            {
                "dimension": "code_comprehension",
                "label": "Code Comprehension",
                "score": 3,
                "insufficient_evidence": False,
                "rationale": "Traced verify_token flow accurately after targeted follow-up.",
                "transcript_refs": ["q_1", "q_1_fu_1"],
                "code_evidence": [ref1],
            },
            {
                "dimension": "edge_case_awareness",
                "label": "Edge-Case Awareness",
                "score": 0,
                "insufficient_evidence": True,
                "rationale": "Insufficient evidence from q_3 response to assess edge-case reasoning.",
                "transcript_refs": ["q_3"],
                "code_evidence": [],
            },
        ],
    }


def test_deterministic_report_includes_all_four_dimensions_evidence_and_guardrails() -> None:
    questions = _make_questions()
    turns = _make_turns(questions)

    report = build_viva_report(
        session_id="sess-1",
        repo_url=REPO_URL,
        questions=questions,
        turns=turns,
        analysis_warnings=["Only Python files were analyzed."],
    )

    assert isinstance(report, VivaReport)
    assert report.repo_url == REPO_URL
    assert "example-team/sample-app" in report.overall_summary
    assert len(report.rubric) == 4
    assert {item.dimension for item in report.rubric} == set(RubricDimension)

    by_dim = {item.dimension: item for item in report.rubric}
    assert by_dim[RubricDimension.ARCHITECTURAL_REASONING].score == 4
    assert by_dim[RubricDimension.ARCHITECTURAL_REASONING].insufficient_evidence is False
    assert by_dim[RubricDimension.CODE_COMPREHENSION].score == 3
    assert by_dim[RubricDimension.EDGE_CASE_AWARENESS].score == 0
    assert by_dim[RubricDimension.EDGE_CASE_AWARENESS].insufficient_evidence is True
    assert "insufficient" in by_dim[RubricDimension.EDGE_CASE_AWARENESS].rationale.lower()

    # Transcript, cognitive tiers, file paths, and line references preserved
    assert [entry.question_id for entry in report.transcript] == ["q_1", "q_2", "q_3"]
    assert [entry.cognitive_tier for entry in report.transcript] == [
        CognitiveTier.CODE_WALKTHROUGH,
        CognitiveTier.DESIGN_RATIONALE,
        CognitiveTier.EDGE_CASE,
    ]
    assert report.transcript[0].code_evidence.file_path == "app/auth.py"
    assert report.transcript[0].code_evidence.start_line == 14
    assert report.transcript[0].followup is not None
    assert "Only Python files were analyzed." in report.limitations
    assert "human" in report.human_review_note.lower()
    assert "cheated" not in report.overall_summary.lower()


def test_all_not_assessable_answers_produce_zero_scores_with_insufficient_evidence() -> None:
    questions = _make_questions()
    turns = _make_turns(questions, all_not_assessable=True)

    report = build_viva_report(
        session_id="sess-zero",
        repo_url=REPO_URL,
        questions=questions,
        turns=turns,
    )

    for item in report.rubric:
        assert item.score == 0
        assert item.insufficient_evidence is True
        assert "insufficient" in item.rationale.lower()


def test_llm_report_valid_and_malformed_retry_once() -> None:
    questions = _make_questions()
    turns = _make_turns(questions)
    valid = _valid_llm_assessment(questions)

    # Valid JSON string on attempt 1
    llm_ok = StubReportLLM([json.dumps(valid)])
    report_ok = build_viva_report(
        session_id="sess-llm",
        repo_url=REPO_URL,
        questions=questions,
        turns=turns,
        llm_client=llm_ok,
    )
    assert len(llm_ok.calls) == 1
    assert report_ok.rubric[1].score == 4

    # Hidden chain_of_thought on attempt 1 -> retries once and succeeds on attempt 2
    with_cot = {**valid, "chain_of_thought": "hidden reasoning"}
    llm_retry = StubReportLLM([with_cot, valid])
    report_retry = build_viva_report(
        session_id="sess-retry",
        repo_url=REPO_URL,
        questions=questions,
        turns=turns,
        llm_client=llm_retry,
    )
    assert len(llm_retry.calls) == 2
    assert llm_retry.calls[1]["previous_errors"] is not None
    assert report_retry.rubric[1].score == 4


@pytest.mark.parametrize(
    "bad_mutation",
    [
        "invented_ref",
        "invented_code",
        "bad_lines",
        "cheating_claim",
    ],
)
def test_llm_invented_evidence_or_prohibited_claims_rejected_and_falls_back(bad_mutation: str) -> None:
    questions = _make_questions()
    turns = _make_turns(questions)
    bad = _valid_llm_assessment(questions)

    if bad_mutation == "invented_ref":
        bad["rubric"][0]["transcript_refs"] = ["q_99"]
    elif bad_mutation == "invented_code":
        bad["rubric"][0]["code_evidence"] = [
            {
                "file_path": "app/invented.py",
                "symbol_name": "fake_fn",
                "start_line": 1,
                "end_line": 5,
            }
        ]
    elif bad_mutation == "bad_lines":
        bad["rubric"][0]["code_evidence"][0]["end_line"] = 99
    elif bad_mutation == "cheating_claim":
        bad["overall_summary"] = "The student cheated and did not write this repository."

    llm = StubReportLLM([bad, "{invalid json"])
    report = build_viva_report(
        session_id="sess-fallback",
        repo_url=REPO_URL,
        questions=questions,
        turns=turns,
        llm_client=llm,
    )

    assert len(llm.calls) == 2
    assert any("fallback" in lim.lower() for lim in report.limitations)
    assert "cheated" not in report.overall_summary.lower()
    assert len(report.rubric) == 4


def test_incomplete_turns_rejected_before_report_generation() -> None:
    questions = _make_questions()
    turns = _make_turns(questions)

    # Missing turn 3
    with pytest.raises(ValueError, match="All questions must be answered"):
        build_viva_report(
            session_id="sess-inc",
            repo_url=REPO_URL,
            questions=questions,
            turns=turns[:2],
        )

    # Pending unanswered follow-up
    pending_fu_turn = turns[0].model_copy(
        update={"followup_answer": None, "followup_evaluation": None}
    )
    with pytest.raises(ValueError, match="must be answered"):
        build_viva_report(
            session_id="sess-inc-fu",
            repo_url=REPO_URL,
            questions=questions,
            turns=[pending_fu_turn, turns[1], turns[2]],
        )


def test_end_to_end_integration_with_viva_session_engine() -> None:
    questions = _make_questions()
    analysis = RepoAnalysisOutput(
        repo_url=REPO_URL,
        default_branch="main",
        supported_languages=["python"],
        hotspots=[
            CodeHotspot(
                hotspot_id=q.evidence.hotspot_id,
                file_path=q.evidence.file_path,
                language="python",
                symbol_name=q.evidence.symbol_name,
                symbol_type=SymbolType.FUNCTION,
                start_line=q.evidence.start_line,
                end_line=q.evidence.end_line,
                snippet=q.evidence.snippet,
                line_count=40,
                hotspot_score=0.9,
                suggested_tiers=[q.cognitive_tier],
            )
            for q in questions
        ],
    )
    engine = VivaSessionEngine(report_builder=VivaReportBuilder())
    session = engine.create_session(analysis, session_id="sess-e2e")

    for q in session.questions:
        outcome = engine.submit_answer(
            "sess-e2e",
            {"question_id": q.question_id, "answer_type": "main", "answer_text": "Detailed explanation."},
        )

    assert outcome.session.status == SessionStatus.COMPLETED
    report = engine.get_report("sess-e2e")
    assert report.session_id == "sess-e2e"
    assert len(report.rubric) == 4
    assert len(report.transcript) == 3


def _make_disjoint_same_symbol_questions_and_turns() -> tuple[list[VivaQuestion], list[QuestionTurn]]:
    q1 = VivaQuestion(
        question_id="q_1",
        order=1,
        cognitive_tier=CognitiveTier.CODE_WALKTHROUGH,
        prompt="Walk through lines 10-15 of verify_token.",
        evidence=CodeEvidence(
            hotspot_id="hs_1",
            file_path="app/auth.py",
            symbol_name="verify_token",
            start_line=10,
            end_line=15,
            snippet="def verify_token(token: str):\n    if not token:\n        raise ValueError('empty')",
        ),
        expected_concepts=["checks empty token"],
    )
    q2 = VivaQuestion(
        question_id="q_2",
        order=2,
        cognitive_tier=CognitiveTier.EDGE_CASE,
        prompt="Walk through lines 30-35 of verify_token.",
        evidence=CodeEvidence(
            hotspot_id="hs_2",
            file_path="app/auth.py",
            symbol_name="verify_token",
            start_line=30,
            end_line=35,
            snippet="    if expired:\n        raise PermissionError('expired')\n    return payload",
        ),
        expected_concepts=["checks expiration"],
    )
    turns = [
        QuestionTurn(
            question_id=q.question_id,
            main_answer="Explained behavior.",
            main_input_mode=InputMode.TYPED,
            main_evaluation=AnswerEvaluation(
                turn_type=AnswerType.MAIN,
                assessment_label=AssessmentLabel.SUFFICIENT,
                comprehension_summary="Accurate explanation.",
                needs_followup=False,
            ),
        )
        for q in (q1, q2)
    ]
    return [q1, q2], turns


def test_exact_evidence_intervals_accept_contained_and_reject_outside_or_gap() -> None:
    questions, turns = _make_disjoint_same_symbol_questions_and_turns()
    base_payload = _valid_llm_assessment(questions)

    # 1. Range strictly inside an allowed interval (11-14 inside 10-15, and 31-34 inside 30-35) -> accepted
    inside_payload = json.loads(json.dumps(base_payload))
    inside_payload["rubric"][0]["transcript_refs"] = ["q_1", "q_2"]
    inside_payload["rubric"][0]["code_evidence"] = [
        {"file_path": "app/auth.py", "symbol_name": "verify_token", "start_line": 11, "end_line": 14},
        {"file_path": "app/auth.py", "symbol_name": "verify_token", "start_line": 31, "end_line": 34},
    ]
    inside_payload["rubric"][1]["transcript_refs"] = ["q_2"]
    inside_payload["rubric"][1]["code_evidence"] = [
        {"file_path": "app/auth.py", "symbol_name": "verify_token", "start_line": 30, "end_line": 35}
    ]
    inside_payload["rubric"][2]["transcript_refs"] = ["q_1"]
    inside_payload["rubric"][2]["code_evidence"] = [
        {"file_path": "app/auth.py", "symbol_name": "verify_token", "start_line": 10, "end_line": 15}
    ]
    inside_payload["rubric"][3]["transcript_refs"] = ["q_2"]

    llm_ok = StubReportLLM([inside_payload])
    report_ok = build_viva_report(
        session_id="sess-intervals-ok",
        repo_url=REPO_URL,
        questions=questions,
        turns=turns,
        llm_client=llm_ok,
    )
    assert len(llm_ok.calls) == 1
    assert report_ok.rubric[0].code_evidence[0].start_line == 11
    assert report_ok.rubric[0].code_evidence[1].start_line == 31

    # 2. Range outside all allowed intervals (lines 1-5) -> rejected and falls back
    outside_payload = json.loads(json.dumps(inside_payload))
    outside_payload["rubric"][0]["code_evidence"] = [
        {"file_path": "app/auth.py", "symbol_name": "verify_token", "start_line": 1, "end_line": 5}
    ]
    llm_outside = StubReportLLM([outside_payload, outside_payload])
    report_outside = build_viva_report(
        session_id="sess-intervals-outside",
        repo_url=REPO_URL,
        questions=questions,
        turns=turns,
        llm_client=llm_outside,
    )
    assert len(llm_outside.calls) == 2
    assert any("fallback" in lim.lower() for lim in report_outside.limitations)

    # 3. Range falling in the gap between disjoint intervals (18-25) -> rejected and falls back
    gap_payload = json.loads(json.dumps(inside_payload))
    gap_payload["rubric"][0]["code_evidence"] = [
        {"file_path": "app/auth.py", "symbol_name": "verify_token", "start_line": 18, "end_line": 25}
    ]
    llm_gap = StubReportLLM([gap_payload, gap_payload])
    report_gap = build_viva_report(
        session_id="sess-intervals-gap",
        repo_url=REPO_URL,
        questions=questions,
        turns=turns,
        llm_client=llm_gap,
    )
    assert len(llm_gap.calls) == 2
    assert any("fallback" in lim.lower() for lim in report_gap.limitations)

    # 4. Range spanning across the gap (12-32) -> rejected and falls back
    spanning_payload = json.loads(json.dumps(inside_payload))
    spanning_payload["rubric"][0]["code_evidence"] = [
        {"file_path": "app/auth.py", "symbol_name": "verify_token", "start_line": 12, "end_line": 32}
    ]
    llm_span = StubReportLLM([spanning_payload, spanning_payload])
    report_span = build_viva_report(
        session_id="sess-intervals-span",
        repo_url=REPO_URL,
        questions=questions,
        turns=turns,
        llm_client=llm_span,
    )
    assert len(llm_span.calls) == 2
    assert any("fallback" in lim.lower() for lim in report_span.limitations)


def test_empty_conceptual_clarity_code_evidence_is_grounded_from_transcript_refs() -> None:
    questions = _make_questions()
    turns = _make_turns(questions)
    payload = _valid_llm_assessment(questions)
    payload["rubric"][0]["code_evidence"] = []
    payload["rubric"][0]["transcript_refs"] = ["q_1", "q_1_fu_1", "q_2"]

    llm = StubReportLLM([payload])
    report = build_viva_report(
        session_id="sess-cc-backfill",
        repo_url=REPO_URL,
        questions=questions,
        turns=turns,
        llm_client=llm,
    )

    assert len(llm.calls) == 1
    assert not any("fallback" in lim.lower() for lim in report.limitations)
    by_dim = {item.dimension: item for item in report.rubric}
    cc = by_dim[RubricDimension.CONCEPTUAL_CLARITY]
    assert cc.score == 3
    assert [(ref.file_path, ref.symbol_name, ref.start_line, ref.end_line) for ref in cc.code_evidence] == [
        ("app/auth.py", "verify_token", 14, 17),
        ("app/service.py", "process_order", 10, 13),
    ]
    assert by_dim[RubricDimension.EDGE_CASE_AWARENESS].insufficient_evidence is True
    assert by_dim[RubricDimension.EDGE_CASE_AWARENESS].code_evidence == []


def test_assessable_dimension_missing_both_code_evidence_and_refs_retries_then_falls_back() -> None:
    questions = _make_questions()
    turns = _make_turns(questions)
    missing_both = _valid_llm_assessment(questions)
    missing_both["rubric"][0]["transcript_refs"] = []
    missing_both["rubric"][0]["code_evidence"] = []

    valid = _valid_llm_assessment(questions)
    llm_retry_ok = StubReportLLM([missing_both, valid])
    report_ok = build_viva_report(
        session_id="sess-cc-retry-ok",
        repo_url=REPO_URL,
        questions=questions,
        turns=turns,
        llm_client=llm_retry_ok,
    )
    assert len(llm_retry_ok.calls) == 2
    assert llm_retry_ok.calls[1]["previous_errors"] is not None
    assert not any("fallback" in lim.lower() for lim in report_ok.limitations)
    assert len(report_ok.rubric[0].code_evidence) == 2

    llm_retry_fail = StubReportLLM([missing_both, missing_both])
    report_fb = build_viva_report(
        session_id="sess-cc-retry-fb",
        repo_url=REPO_URL,
        questions=questions,
        turns=turns,
        llm_client=llm_retry_fail,
    )
    assert len(llm_retry_fail.calls) == 2
    assert any("fallback" in lim.lower() for lim in report_fb.limitations)
    by_dim_fb = {item.dimension: item for item in report_fb.rubric}
    assert by_dim_fb[RubricDimension.CONCEPTUAL_CLARITY].code_evidence

