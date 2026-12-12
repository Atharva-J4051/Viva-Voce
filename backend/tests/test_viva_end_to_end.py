"""End-to-end integration tests across the complete Atharva VivaVoce backend pipeline."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services.viva.evidence_validator import validate_code_evidence
from app.services.viva.models import (
    AnswerType,
    AssessmentLabel,
    CodeHotspot,
    CognitiveTier,
    FollowUpQuestion,
    QuestionTurn,
    RepoAnalysisOutput,
    RubricDimension,
    SessionStatus,
    SymbolType,
    TranscriptEntry,
    VivaQuestion,
)
from app.services.viva.question_planner import plan_viva_questions
from app.services.viva.report_builder import VivaReportBuilder, build_viva_report
from app.services.viva.session_engine import (
    InvalidSessionStateError,
    ReportNotReadyError,
    VivaSessionEngine,
)

ALPHA_REPO_URL = "https://github.com/example-team/order-guard"
BETA_REPO_URL = "https://github.com/example-team/rate-limiter"


def _make_realistic_analysis(
    repo_url: str = ALPHA_REPO_URL,
    hotspot_count: int = 4,
    prefix: str = "app",
) -> RepoAnalysisOutput:
    specs = [
        (
            "hs_1",
            f"{prefix}/auth.py",
            "verify_token",
            "def verify_token(token: str) -> dict:",
            14,
            18,
            (
                "def verify_token(token: str) -> dict:\n"
                "    if not token or not token.strip():\n"
                "        raise ValueError('Missing token')\n"
                "    parts = token.split('.')\n"
                "    return {'sub': parts[0]}"
            ),
            0.96,
            ["validates non-empty token and splits payload"],
            [CognitiveTier.CODE_WALKTHROUGH],
            ["ValueError"],
        ),
        (
            "hs_2",
            f"{prefix}/orders.py",
            "create_order",
            "def create_order(payload: dict, repo: OrderRepo) -> str:",
            22,
            26,
            (
                "def create_order(payload: dict, repo: OrderRepo) -> str:\n"
                "    if 'items' not in payload or not payload['items']:\n"
                "        raise ValueError('Order must include items')\n"
                "    order_id = repo.save(payload)\n"
                "    return order_id"
            ),
            0.91,
            ["validates order items before calling repository save"],
            [CognitiveTier.DESIGN_RATIONALE],
            ["OrderRepo", "ValueError"],
        ),
        (
            "hs_3",
            f"{prefix}/limits.py",
            "parse_quantity",
            "def parse_quantity(raw: str) -> int:",
            8,
            12,
            (
                "def parse_quantity(raw: str) -> int:\n"
                "    qty = int(raw)\n"
                "    if qty < 1 or qty > 50:\n"
                "        raise ValueError('Quantity out of bounds')\n"
                "    return qty"
            ),
            0.88,
            ["enforces integer parsing and 1..50 quantity bounds"],
            [CognitiveTier.EDGE_CASE],
            ["int", "ValueError"],
        ),
        (
            "hs_4",
            f"{prefix}/summary.py",
            "format_receipt",
            "def format_receipt(lines: list[str]) -> str:",
            30,
            34,
            (
                "def format_receipt(lines: list[str]) -> str:\n"
                "    cleaned = [line.strip() for line in lines if line.strip()]\n"
                "    if not cleaned:\n"
                "        return 'EMPTY'\n"
                "    return '\\n'.join(cleaned)"
            ),
            0.82,
            ["filters blank receipt lines with EMPTY fallback"],
            [CognitiveTier.MODIFICATION_CHALLENGE],
            [],
        ),
    ]
    hotspots = [
        CodeHotspot(
            hotspot_id=hs_id,
            file_path=path,
            language="python",
            symbol_name=symbol,
            symbol_type=SymbolType.FUNCTION,
            signature=sig,
            start_line=start,
            end_line=end,
            snippet=snippet,
            line_count=60,
            hotspot_score=score,
            hotspot_reasons=reasons,
            suggested_tiers=tiers,
            dependencies=deps,
        )
        for hs_id, path, symbol, sig, start, end, snippet, score, reasons, tiers, deps in specs[:hotspot_count]
    ]
    return RepoAnalysisOutput(
        repo_url=repo_url,
        default_branch="main",
        supported_languages=["python"],
        unsupported_files_count=3,
        warnings=["Static parsing inspected Python files only; 3 non-Python files were skipped."],
        hotspots=hotspots,
    )


class StubQuestionPlannerLLM:
    def __init__(self, responses: list[Any] | None = None) -> None:
        self.responses = list(responses) if responses is not None else None
        self.calls: list[dict[str, Any]] = []

    def generate_questions(
        self,
        *,
        repo_url: str,
        hotspots: list[CodeHotspot],
        target_count: int,
        allowed_tiers: list[CognitiveTier],
        previous_errors: list[str] | None = None,
    ) -> Any:
        self.calls.append(
            {
                "repo_url": repo_url,
                "hotspot_ids": [hs.hotspot_id for hs in hotspots],
                "target_count": target_count,
                "previous_errors": previous_errors,
            }
        )
        if self.responses is not None:
            return self.responses.pop(0)

        tier_sequence = [
            CognitiveTier.CODE_WALKTHROUGH,
            CognitiveTier.DESIGN_RATIONALE,
            CognitiveTier.EDGE_CASE,
            CognitiveTier.MODIFICATION_CHALLENGE,
        ]
        items = []
        for idx, hs in enumerate(hotspots[:target_count]):
            tier = hs.suggested_tiers[0] if hs.suggested_tiers else tier_sequence[idx % len(tier_sequence)]
            items.append(
                {
                    "cognitive_tier": tier.value,
                    "prompt": f"Explain `{hs.symbol_name}` in `{hs.file_path}` (lines {hs.start_line}-{hs.end_line}).",
                    "evidence": {
                        "hotspot_id": hs.hotspot_id,
                        "file_path": hs.file_path,
                        "symbol_name": hs.symbol_name,
                        "start_line": hs.start_line,
                        "end_line": hs.end_line,
                        "snippet": hs.snippet,
                    },
                    "expected_concepts": [f"behavior of {hs.symbol_name}"],
                }
            )
        return json.dumps({"questions": items})


class StubEvaluatorLLM:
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
                "turn_type": turn_type,
                "student_answer": student_answer,
                "main_answer": main_answer,
                "followup_question": followup_question,
            }
        )
        return self.responses.pop(0)


class StubReportLLM:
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
        self.calls.append({"session_id": session_id, "repo_url": repo_url, "previous_errors": previous_errors})
        return self.responses.pop(0)


def test_full_end_to_end_viva_workflow_with_stub_llms() -> None:
    analysis = _make_realistic_analysis(ALPHA_REPO_URL, hotspot_count=4)

    # Confirm direct question planner call produces 4 grounded questions
    planner_llm = StubQuestionPlannerLLM()
    direct_plan = plan_viva_questions(analysis, llm_client=planner_llm)
    assert direct_plan.sufficient_evidence is True
    assert len(direct_plan.questions) == 4

    evaluator_llm = StubEvaluatorLLM(
        [
            # Q1 main: incomplete -> triggers q_1_fu_1
            {
                "turn_type": "main",
                "assessment_label": "incomplete",
                "comprehension_summary": "Noted the empty check, missed ValueError and token split.",
                "matched_concepts": ["checks empty token"],
                "missing_or_inconsistent_points": ["raises ValueError and splits on '.'"],
                "needs_followup": True,
                "followup_prompt": "Which exception is raised on empty input and how is a valid token parsed?",
            },
            # Q1 follow-up: sufficient -> advances to Q2 (no 2nd follow-up)
            {
                "turn_type": "followup",
                "assessment_label": "sufficient",
                "comprehension_summary": "Correctly identified ValueError and dot-splitting.",
                "matched_concepts": ["raises ValueError", "splits on '.'"],
                "missing_or_inconsistent_points": [],
                "needs_followup": False,
                "followup_prompt": None,
            },
            # Q2 main: sufficient -> advances directly to Q3
            {
                "turn_type": "main",
                "assessment_label": "sufficient",
                "comprehension_summary": "Explained validation before repository persistence.",
                "matched_concepts": ["validates items before repo.save"],
                "missing_or_inconsistent_points": [],
                "needs_followup": False,
                "followup_prompt": None,
            },
            # Q3 main: vague -> triggers q_3_fu_1
            {
                "turn_type": "main",
                "assessment_label": "vague",
                "comprehension_summary": "Mentioned number validation without specifying bounds.",
                "matched_concepts": ["parses integer"],
                "missing_or_inconsistent_points": ["1 to 50 bounds and ValueError"],
                "needs_followup": True,
                "followup_prompt": "What numeric range is valid in parse_quantity and what happens outside it?",
            },
            # Q3 follow-up: partial/incomplete -> still NO 2nd follow-up, advances to Q4
            {
                "turn_type": "followup",
                "assessment_label": "incomplete",
                "comprehension_summary": "Identified ValueError for < 1, missed upper bound 50.",
                "matched_concepts": ["lower bound 1"],
                "missing_or_inconsistent_points": ["upper bound 50"],
                "needs_followup": False,
                "followup_prompt": None,
            },
            # Q4 main: sufficient -> completes session
            {
                "turn_type": "main",
                "assessment_label": "sufficient",
                "comprehension_summary": "Explained safe extension points while preserving EMPTY fallback.",
                "matched_concepts": ["EMPTY fallback and stripping"],
                "missing_or_inconsistent_points": [],
                "needs_followup": False,
                "followup_prompt": None,
            },
        ]
    )

    report_llm = StubReportLLM(
        [
            json.dumps(
                {
                    "overall_summary": (
                        "For example-team/order-guard, the student demonstrated clear comprehension of "
                        "input validation and order flow, with minor edge-case gaps on upper bounds."
                    ),
                    "rubric": [
                        {
                            "dimension": "conceptual_clarity",
                            "label": "Conceptual Clarity",
                            "score": 3,
                            "insufficient_evidence": False,
                            "rationale": "Clearly explained token and order validation after Q1 follow-up.",
                            "transcript_refs": ["q_1", "q_1_fu_1", "q_2"],
                            "code_evidence": [
                                {"file_path": "app/auth.py", "symbol_name": "verify_token", "start_line": 14, "end_line": 18},
                                {"file_path": "app/orders.py", "symbol_name": "create_order", "start_line": 22, "end_line": 26},
                            ],
                        },
                        {
                            "dimension": "architectural_reasoning",
                            "label": "Architectural Reasoning",
                            "score": 4,
                            "insufficient_evidence": False,
                            "rationale": "Accurately explained pre-persistence checks in create_order and safe extension of format_receipt.",
                            "transcript_refs": ["q_2", "q_4"],
                            "code_evidence": [
                                {"file_path": "app/orders.py", "symbol_name": "create_order", "start_line": 22, "end_line": 26},
                                {"file_path": "app/summary.py", "symbol_name": "format_receipt", "start_line": 30, "end_line": 34},
                            ],
                        },
                        {
                            "dimension": "code_comprehension",
                            "label": "Code Comprehension",
                            "score": 3,
                            "insufficient_evidence": False,
                            "rationale": "Accurately traced verify_token execution once prompted on ValueError and split.",
                            "transcript_refs": ["q_1", "q_1_fu_1"],
                            "code_evidence": [
                                {"file_path": "app/auth.py", "symbol_name": "verify_token", "start_line": 14, "end_line": 18},
                            ],
                        },
                        {
                            "dimension": "edge_case_awareness",
                            "label": "Edge-Case Awareness",
                            "score": 2,
                            "insufficient_evidence": False,
                            "rationale": "Identified lower bound in parse_quantity on follow-up, missed upper bound > 50.",
                            "transcript_refs": ["q_3", "q_3_fu_1"],
                            "code_evidence": [
                                {"file_path": "app/limits.py", "symbol_name": "parse_quantity", "start_line": 8, "end_line": 12},
                            ],
                        },
                    ],
                }
            )
        ]
    )

    engine = VivaSessionEngine(
        question_llm=StubQuestionPlannerLLM(),
        evaluator_llm=evaluator_llm,
        report_builder=VivaReportBuilder(llm_client=report_llm),
    )

    session = engine.create_session(analysis, session_id="e2e-session-1")
    assert session.status == SessionStatus.IN_PROGRESS
    assert len(session.questions) == 4
    assert session.report is None

    # Q1 main -> awaiting_followup
    o1 = engine.submit_answer("e2e-session-1", {"question_id": "q_1", "answer_type": "main", "answer_text": "Checks empty token."})
    assert o1.session.status == SessionStatus.AWAITING_FOLLOWUP
    assert o1.next_followup is not None and o1.next_followup.followup_id == "q_1_fu_1"

    # Cannot fetch report mid-session
    with pytest.raises(ReportNotReadyError):
        engine.get_report("e2e-session-1")

    # Q1 follow-up -> advances to Q2, no second follow-up
    o1_fu = engine.submit_answer("e2e-session-1", {"question_id": "q_1_fu_1", "answer_type": "followup", "answer_text": "Raises ValueError and splits on '.'."})
    assert o1_fu.session.status == SessionStatus.IN_PROGRESS
    assert o1_fu.next_followup is None
    assert o1_fu.next_main_question is not None and o1_fu.next_main_question.question_id == "q_2"

    # Q2 main -> advances directly to Q3
    o2 = engine.submit_answer("e2e-session-1", {"question_id": "q_2", "answer_type": "main", "answer_text": "Checks items before calling repo.save."})
    assert o2.session.status == SessionStatus.IN_PROGRESS
    assert o2.next_main_question is not None and o2.next_main_question.question_id == "q_3"

    # Q3 main (vague) -> awaiting_followup
    o3 = engine.submit_answer("e2e-session-1", {"question_id": "q_3", "answer_type": "main", "answer_text": "Checks number."})
    assert o3.session.status == SessionStatus.AWAITING_FOLLOWUP
    assert o3.next_followup is not None and o3.next_followup.followup_id == "q_3_fu_1"

    # Q3 follow-up (even incomplete) -> no 2nd follow-up, advances to Q4
    o3_fu = engine.submit_answer("e2e-session-1", {"question_id": "q_3_fu_1", "answer_type": "followup", "answer_text": "Raises ValueError below 1."})
    assert o3_fu.session.status == SessionStatus.IN_PROGRESS
    assert o3_fu.next_followup is None
    assert o3_fu.next_main_question is not None and o3_fu.next_main_question.question_id == "q_4"

    # Still not completed before Q4
    assert engine.get_session("e2e-session-1").report is None

    # Q4 main -> completes session and builds report
    o4 = engine.submit_answer("e2e-session-1", {"question_id": "q_4", "answer_type": "main", "answer_text": "Keep strip and EMPTY fallback intact."})
    assert o4.session.status == SessionStatus.COMPLETED
    assert o4.next_main_question is None
    assert o4.next_followup is None

    report = engine.get_report("e2e-session-1")
    assert report.session_id == "e2e-session-1"
    assert report.repo_url == ALPHA_REPO_URL
    assert [entry.question_id for entry in report.transcript] == ["q_1", "q_2", "q_3", "q_4"]
    assert [entry.cognitive_tier for entry in report.transcript] == [
        CognitiveTier.CODE_WALKTHROUGH,
        CognitiveTier.DESIGN_RATIONALE,
        CognitiveTier.EDGE_CASE,
        CognitiveTier.MODIFICATION_CHALLENGE,
    ]
    assert report.transcript[0].followup is not None
    assert report.transcript[0].followup.followup_id == "q_1_fu_1"
    assert report.transcript[1].followup is None
    assert report.transcript[2].followup is not None
    assert report.transcript[2].followup.followup_id == "q_3_fu_1"
    assert report.transcript[3].followup is None

    by_dim = {item.dimension: item for item in report.rubric}
    assert set(by_dim) == set(RubricDimension)
    assert by_dim[RubricDimension.CONCEPTUAL_CLARITY].score == 3
    assert by_dim[RubricDimension.ARCHITECTURAL_REASONING].score == 4
    assert by_dim[RubricDimension.CODE_COMPREHENSION].score == 3
    assert by_dim[RubricDimension.EDGE_CASE_AWARENESS].score == 2
    assert all(0 <= item.score <= 4 for item in report.rubric)
    assert "human" in report.human_review_note.lower()
    assert "Static parsing inspected Python files only; 3 non-Python files were skipped." in report.limitations


def test_insufficient_repository_evidence_never_fabricates_questions() -> None:
    analysis = _make_realistic_analysis(ALPHA_REPO_URL, hotspot_count=2)
    question_llm = StubQuestionPlannerLLM()
    engine = VivaSessionEngine(question_llm=question_llm)

    session = engine.create_session(analysis, session_id="e2e-insufficient")

    assert session.status == SessionStatus.INSUFFICIENT_EVIDENCE
    assert session.questions == []
    assert session.report is None
    assert question_llm.calls == []

    with pytest.raises(ReportNotReadyError):
        engine.get_report("e2e-insufficient")

    with pytest.raises(InvalidSessionStateError):
        engine.submit_answer(
            "e2e-insufficient",
            {"question_id": "q_1", "answer_type": "main", "answer_text": "Attempt."},
        )


def test_unanswered_followup_blocks_completion_and_report_until_answered() -> None:
    analysis = _make_realistic_analysis(ALPHA_REPO_URL, hotspot_count=3)
    evaluator_llm = StubEvaluatorLLM(
        [
            {
                "turn_type": "main",
                "assessment_label": "sufficient",
                "comprehension_summary": "Good.",
                "matched_concepts": ["token check"],
                "missing_or_inconsistent_points": [],
                "needs_followup": False,
                "followup_prompt": None,
            },
            {
                "turn_type": "main",
                "assessment_label": "sufficient",
                "comprehension_summary": "Good.",
                "matched_concepts": ["order save"],
                "missing_or_inconsistent_points": [],
                "needs_followup": False,
                "followup_prompt": None,
            },
            # Final question (Q3) is inconsistent -> mandatory follow-up blocks completion
            {
                "turn_type": "main",
                "assessment_label": "inconsistent",
                "comprehension_summary": "Claimed parse_quantity returns None on error.",
                "matched_concepts": [],
                "missing_or_inconsistent_points": ["raises ValueError when out of bounds"],
                "needs_followup": False,
                "followup_prompt": None,
            },
            {
                "turn_type": "followup",
                "assessment_label": "sufficient",
                "comprehension_summary": "Corrected to ValueError.",
                "matched_concepts": ["raises ValueError"],
                "missing_or_inconsistent_points": [],
                "needs_followup": False,
                "followup_prompt": None,
            },
        ]
    )
    engine = VivaSessionEngine(evaluator_llm=evaluator_llm)
    engine.create_session(analysis, session_id="e2e-pending-fu")

    engine.submit_answer("e2e-pending-fu", {"question_id": "q_1", "answer_type": "main", "answer_text": "Explains verify_token."})
    engine.submit_answer("e2e-pending-fu", {"question_id": "q_2", "answer_type": "main", "answer_text": "Explains create_order."})
    out3 = engine.submit_answer("e2e-pending-fu", {"question_id": "q_3", "answer_type": "main", "answer_text": "Returns None on error."})

    assert out3.session.status == SessionStatus.AWAITING_FOLLOWUP
    assert out3.session.report is None
    assert out3.next_followup is not None and out3.next_followup.followup_id == "q_3_fu_1"

    with pytest.raises(ReportNotReadyError):
        engine.get_report("e2e-pending-fu")

    # Direct build_viva_report call also rejects unanswered follow-up
    with pytest.raises(ValueError, match="must be answered"):
        build_viva_report(
            session_id="e2e-pending-fu",
            repo_url=ALPHA_REPO_URL,
            questions=out3.session.questions,
            turns=out3.session.turns,
        )

    # Answering the follow-up completes the session and produces report
    out3_fu = engine.submit_answer(
        "e2e-pending-fu",
        {"question_id": "q_3_fu_1", "answer_type": "followup", "answer_text": "It raises ValueError."},
    )
    assert out3_fu.session.status == SessionStatus.COMPLETED
    report = engine.get_report("e2e-pending-fu")
    assert report.transcript[2].followup is not None


def test_invalid_evidence_from_llms_never_enters_questions_or_final_report() -> None:
    analysis = _make_realistic_analysis(ALPHA_REPO_URL, hotspot_count=3)

    # Question planner LLM injects fabricated file/snippet on both attempts -> deterministic grounded fallback
    bad_question_payload = {
        "questions": [
            {
                "cognitive_tier": "code_walkthrough",
                "prompt": "Explain invented function.",
                "evidence": {
                    "hotspot_id": "hs_fake",
                    "file_path": "app/invented.py",
                    "symbol_name": "fake_fn",
                    "start_line": 1,
                    "end_line": 3,
                    "snippet": "def fake_fn():\n    return 42",
                },
                "expected_concepts": ["fake"],
            }
        ]
    }
    question_llm = StubQuestionPlannerLLM([bad_question_payload, bad_question_payload])

    # Report LLM injects unverified file_path & invented transcript_ref -> falls back to deterministic report
    bad_report_payload = {
        "overall_summary": "Summary.",
        "rubric": [
            {
                "dimension": "conceptual_clarity",
                "label": "Conceptual Clarity",
                "score": 4,
                "insufficient_evidence": False,
                "rationale": "Strong.",
                "transcript_refs": ["q_99"],
                "code_evidence": [
                    {"file_path": "app/invented.py", "symbol_name": "fake_fn", "start_line": 1, "end_line": 3}
                ],
            },
            {
                "dimension": "architectural_reasoning",
                "label": "Architectural Reasoning",
                "score": 3,
                "insufficient_evidence": False,
                "rationale": "Clear.",
                "transcript_refs": ["q_2"],
                "code_evidence": [],
            },
            {
                "dimension": "code_comprehension",
                "label": "Code Comprehension",
                "score": 3,
                "insufficient_evidence": False,
                "rationale": "Good.",
                "transcript_refs": ["q_1"],
                "code_evidence": [],
            },
            {
                "dimension": "edge_case_awareness",
                "label": "Edge-Case Awareness",
                "score": 3,
                "insufficient_evidence": False,
                "rationale": "Good.",
                "transcript_refs": ["q_3"],
                "code_evidence": [],
            },
        ],
    }
    report_llm = StubReportLLM([bad_report_payload, bad_report_payload])

    engine = VivaSessionEngine(
        question_llm=question_llm,
        report_builder=VivaReportBuilder(llm_client=report_llm),
    )
    session = engine.create_session(analysis, session_id="e2e-invalid-ev")

    assert len(question_llm.calls) == 2
    assert len(session.questions) == 3
    for q in session.questions:
        assert validate_code_evidence(q.evidence, analysis).is_valid is True
        assert q.evidence.file_path != "app/invented.py"

    for q in session.questions:
        engine.submit_answer(
            "e2e-invalid-ev",
            {"question_id": q.question_id, "answer_type": "main", "answer_text": "Explains function."},
        )

    assert len(report_llm.calls) == 2
    report = engine.get_report("e2e-invalid-ev")
    valid_paths = {hs.file_path for hs in analysis.hotspots}
    for entry in report.transcript:
        assert entry.code_evidence.file_path in valid_paths
    for item in report.rubric:
        for ref in item.code_evidence:
            assert ref.file_path in valid_paths


def test_completed_reports_match_their_respective_sessions_and_repositories() -> None:
    alpha_analysis = _make_realistic_analysis(ALPHA_REPO_URL, hotspot_count=3, prefix="alpha")
    beta_analysis = _make_realistic_analysis(BETA_REPO_URL, hotspot_count=3, prefix="beta")

    engine = VivaSessionEngine()
    alpha_session = engine.create_session(alpha_analysis, session_id="sess-alpha")
    beta_session = engine.create_session(beta_analysis, session_id="sess-beta")

    for q in alpha_session.questions:
        engine.submit_answer("sess-alpha", {"question_id": q.question_id, "answer_type": "main", "answer_text": "Alpha answer."})
    for q in beta_session.questions:
        engine.submit_answer("sess-beta", {"question_id": q.question_id, "answer_type": "main", "answer_text": "Beta answer."})

    alpha_report = engine.get_report("sess-alpha")
    beta_report = engine.get_report("sess-beta")

    assert alpha_report.session_id == "sess-alpha"
    assert alpha_report.repo_url == ALPHA_REPO_URL
    assert "order-guard" in alpha_report.overall_summary
    assert all(entry.code_evidence.file_path.startswith("alpha/") for entry in alpha_report.transcript)

    assert beta_report.session_id == "sess-beta"
    assert beta_report.repo_url == BETA_REPO_URL
    assert "rate-limiter" in beta_report.overall_summary
    assert all(entry.code_evidence.file_path.startswith("beta/") for entry in beta_report.transcript)
