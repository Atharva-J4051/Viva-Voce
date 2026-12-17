"""Acceptance tests for Phase 3: coverage matrix, adaptive tiering, seeding, time budget, and Round 1 gate."""

from __future__ import annotations

import sys
from datetime import datetime, timezone
from pathlib import Path

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services.analyzer.fact_extractor import extract_repository_facts
from app.services.analyzer.python_ast_analyzer import PythonASTRepoAnalyzer
from app.services.exam.coverage_matrix import (
    build_question_pool_and_matrix,
    compute_round1_decision,
    select_next_question,
)
from app.services.exam.models import (
    AnswerJobStatus,
    AnswerRecord,
    ExamSessionRecord,
    FactRecord,
    Round1Decision,
    ScoreBreakdown,
    ScoreRecord,
    TrafficLight,
)
from app.services.ingestion.repo_ingestor import IngestedFile, IngestedRepository
from app.services.viva.models import CognitiveTier


def _make_multi_module_repo() -> IngestedRepository:
    files = [
        IngestedFile(
            relative_path=f"app/mod_{i}.py",
            size_bytes=200,
            line_count=8,
            content=(
                f"def process_{i}(item, limit=10):\n"
                f"    if not item:\n"
                f"        raise ValueError('empty')\n"
                f"    if item.qty > limit:\n"
                f"        return helper_{i}(item)\n"
                f"    return item.qty\n"
            ),
        )
        for i in range(1, 5)
    ]
    return IngestedRepository(
        repo_url="https://github.com/example/multi",
        default_branch="main",
        files=files,
    )


def _build_exam_with_seed(seed: int) -> ExamSessionRecord:
    ingested = _make_multi_module_repo()
    analysis = PythonASTRepoAnalyzer().analyze(ingested)
    profiles, vocab = extract_repository_facts(ingested)

    facts: list[FactRecord] = []
    facts_by_id: dict[str, FactRecord] = {}
    for prof in profiles.values():
        for f in prof.facts:
            rec = FactRecord(
                fact_id=f.fact_id,
                module=prof.file_path,
                function=prof.function_name,
                kind=f.kind.value,
                value=f.value,
                file=f.file_path,
                start=f.start_line,
                end=f.end_line,
                sentence=f.sentence,
            )
            facts.append(rec)
            facts_by_id[rec.fact_id] = rec

    modules, cells, pool = build_question_pool_and_matrix(
        analysis=analysis,
        profiles_by_key=profiles,
        facts_by_id=facts_by_id,
        seed=seed,
    )
    now = datetime.now(timezone.utc)
    return ExamSessionRecord(
        id=f"exam-{seed}",
        repo_url=analysis.repo_url,
        repo_name="example/multi",
        seed=seed,
        modules=modules,
        facts=facts,
        coverage_cells=cells,
        question_pool=pool,
        vocab_words=vocab,
        created_at=now,
        updated_at=now,
    )


def _make_answer(question_id: str, total: float | None, light: TrafficLight, round_num: int = 1) -> AnswerRecord:
    return AnswerRecord(
        answer_id=f"ans-{question_id}",
        question_id=question_id,
        round=round_num,
        mode="typed",
        raw_text="answer text",
        final_text="answer text",
        status=AnswerJobStatus.NEEDS_REVIEW if total is None else AnswerJobStatus.SCORED,
        score=ScoreRecord(
            answer_id=f"ans-{question_id}",
            parts=ScoreBreakdown(correctness=3.0, completeness=1.5, consistency=2.0, depth=1.0),
            ai_total=total,
            light=light,
        ),
        created_at=datetime.now(timezone.utc),
    )


def test_coverage_matrix_adaptive_tier_no_repeat_while_untouched_and_time_budget() -> None:
    exam = _build_exam_with_seed(101)
    assert len(exam.modules) == 4
    # At least 2 questions per (module, tier) cell -> 4 * 4 * 2 = 32
    assert len(exam.question_pool) >= 32

    # Q1 on untouched module 1
    q1 = select_next_question(exam, round_number=1, round_remaining_seconds=360)
    assert q1 is not None
    assert q1.tier == CognitiveTier.CODE_WALKTHROUGH
    exam.asked_question_ids.append(q1.question_id)
    for c in exam.coverage_cells:
        if c.module == q1.module and c.tier == q1.tier:
            c.status = c.status.STRONG

    # Strong answer -> harder tier (Edge-Case or Modification) on an untouched module (no module repeats!)
    exam.answers.append(_make_answer(q1.question_id, 8.5, TrafficLight.GREEN))
    q2 = select_next_question(exam, round_number=1, round_remaining_seconds=280)
    assert q2 is not None
    assert q2.module != q1.module
    assert q2.tier in {CognitiveTier.EDGE_CASE, CognitiveTier.MODIFICATION_CHALLENGE}

    # Weak answer -> drops back to Walkthrough on another untouched module
    exam.asked_question_ids.append(q2.question_id)
    for c in exam.coverage_cells:
        if c.module == q2.module and c.tier == q2.tier:
            c.status = c.status.WEAK
    exam.answers.append(_make_answer(q2.question_id, 3.0, TrafficLight.RED))
    q3 = select_next_question(exam, round_number=1, round_remaining_seconds=200)
    assert q3 is not None
    assert q3.module not in {q1.module, q2.module}
    assert q3.tier == CognitiveTier.CODE_WALKTHROUGH

    # Time budget: never start a question with < 60 seconds left
    assert select_next_question(exam, round_number=1, round_remaining_seconds=59) is None


def test_different_seeds_draw_different_question_sets() -> None:
    exam_a = _build_exam_with_seed(11)
    exam_b = _build_exam_with_seed(9999)
    texts_a = [q.text for q in exam_a.question_pool]
    texts_b = [q.text for q in exam_b.question_pool]
    assert texts_a != texts_b


def test_round1_gate_with_needs_human_review_bounds() -> None:
    # 1) All scored >= 6.0 -> passed
    assert compute_round1_decision([_make_answer("q1", 7.0, TrafficLight.GREEN)], pass_mark=6.0) == Round1Decision.PASSED

    # 2) One needs_review (0..10) + one 9.0 -> min avg 4.5 (<6), max avg 9.5 (>=6) -> waiting
    assert (
        compute_round1_decision(
            [_make_answer("q1", 9.0, TrafficLight.GREEN), _make_answer("q2", None, TrafficLight.GREY)],
            pass_mark=6.0,
        )
        == Round1Decision.WAITING
    )

    # 3) One needs_review + three 9.0s -> min avg 27/4=6.75 >= 6.0 -> passed even if review is 0!
    assert (
        compute_round1_decision(
            [
                _make_answer("q1", 9.0, TrafficLight.GREEN),
                _make_answer("q2", 9.0, TrafficLight.GREEN),
                _make_answer("q3", 9.0, TrafficLight.GREEN),
                _make_answer("q4", None, TrafficLight.GREY),
            ],
            pass_mark=6.0,
        )
        == Round1Decision.PASSED
    )

    # 4) One needs_review + three 1.0s -> max avg 13/4=3.25 < 6.0 -> not_passed even if review is 10!
    assert (
        compute_round1_decision(
            [
                _make_answer("q1", 1.0, TrafficLight.RED),
                _make_answer("q2", 1.0, TrafficLight.RED),
                _make_answer("q3", 1.0, TrafficLight.RED),
                _make_answer("q4", None, TrafficLight.GREY),
            ],
            pass_mark=6.0,
        )
        == Round1Decision.NOT_PASSED
    )
