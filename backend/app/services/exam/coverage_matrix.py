"""Coverage matrix, seeded question pool, adaptive selection, and Round 1 pass gate (Sections 5 & 7.1)."""

from __future__ import annotations

import random
from collections.abc import Sequence

from app.services.analyzer.fact_extractor import FactKind, FunctionFactProfile
from app.services.exam.models import (
    AnswerJobStatus,
    AnswerRecord,
    CellStatus,
    CoverageCell,
    ExamQuestionRecord,
    ExamSessionRecord,
    FactRecord,
    KeyPointRecord,
    Round1Decision,
    TrafficLight,
)
from app.services.viva.models import CodeHotspot, CognitiveTier, RepoAnalysisOutput

TIER_ORDER: tuple[CognitiveTier, ...] = (
    CognitiveTier.CODE_WALKTHROUGH,
    CognitiveTier.DESIGN_RATIONALE,
    CognitiveTier.EDGE_CASE,
    CognitiveTier.MODIFICATION_CHALLENGE,
)

MAX_MODULES = 5
ROUND1_TARGET_QUESTIONS = 4
ROUND2_TARGET_QUESTIONS = 3
MIN_SECONDS_TO_START_QUESTION = 60


def select_hotspot_modules(
    analysis: RepoAnalysisOutput,
    *,
    max_modules: int = MAX_MODULES,
) -> list[tuple[str, CodeHotspot]]:
    """Pick up to 5 distinct hotspot modules ordered by hotspot_score descending."""
    sorted_hotspots = sorted(
        analysis.hotspots,
        key=lambda h: (-h.hotspot_score, h.file_path, h.start_line),
    )
    selected: list[tuple[str, CodeHotspot]] = []
    seen_files: set[str] = set()
    for hs in sorted_hotspots:
        if hs.file_path in seen_files:
            continue
        seen_files.add(hs.file_path)
        selected.append((hs.file_path, hs))
        if len(selected) >= max_modules:
            break

    # If a repo has < max_modules files but multiple distinct functions in the same file,
    # include distinct symbols so the coverage grid still has up to 5 modules.
    if len(selected) < max_modules:
        seen_ids = {hs.hotspot_id for _, hs in selected}
        for hs in sorted_hotspots:
            if hs.hotspot_id in seen_ids:
                continue
            mod_label = f"{hs.file_path}::{hs.symbol_name}"
            selected.append((mod_label, hs))
            seen_ids.add(hs.hotspot_id)
            if len(selected) >= max_modules:
                break

    return selected


def _build_key_points_and_facts(
    hotspot: CodeHotspot,
    profile: FunctionFactProfile | None,
) -> tuple[list[KeyPointRecord], str, list[str]]:
    if profile is not None and profile.facts:
        # Prefer behavioral facts (check, raise, except, early_return, call, signature, async)
        priority = {
            FactKind.CHECK: 0,
            FactKind.RAISE: 1,
            FactKind.EXCEPT: 2,
            FactKind.EARLY_RETURN: 3,
            FactKind.CALL: 4,
            FactKind.SIGNATURE: 5,
            FactKind.ASYNC: 6,
        }
        ordered = sorted(profile.facts, key=lambda f: (priority.get(f.kind, 9), f.start_line))
        selected = ordered[: min(5, len(ordered))]
        if len(selected) < 3 and len(ordered) >= 3:
            selected = ordered[:3]
        key_points = [KeyPointRecord(fact_id=f.fact_id, description=f.sentence) for f in selected]
        good_answer = " ".join(f.sentence for f in selected[:3])
        hints = [
            f"Look at lines {hotspot.start_line}-{hotspot.end_line} in `{hotspot.file_path}` and trace the first condition or signature.",
            f"Specifically inspect `{selected[0].sentence}`"
            + (f" and `{selected[1].sentence}`." if len(selected) > 1 else "."),
        ]
        return key_points, good_answer, hints

    return (
        [],
        f"Explain what `{hotspot.symbol_name}` in `{hotspot.file_path}` does across lines {hotspot.start_line}-{hotspot.end_line}.",
        [
            f"Start from the signature of `{hotspot.symbol_name}` at line {hotspot.start_line}.",
            f"Describe the main inputs, checks, and return behavior inside `{hotspot.symbol_name}`.",
        ],
    )


def _question_variants_for_tier(
    hotspot: CodeHotspot,
    tier: CognitiveTier,
    profile: FunctionFactProfile | None,
) -> list[str]:
    sym = hotspot.symbol_name
    span = f"lines {hotspot.start_line}–{hotspot.end_line} of `{hotspot.file_path}`"
    checks = [f.value.get("condition") for f in (profile.facts if profile else []) if f.kind == FactKind.CHECK]
    calls = [f.value.get("name") for f in (profile.facts if profile else []) if f.kind == FactKind.CALL]

    if tier == CognitiveTier.CODE_WALKTHROUGH:
        q1 = f"Walk through `{sym}` at {span}: what happens step by step from input to return?"
        q2 = (
            f"In `{sym}` ({span}), trace the execution flow when `{checks[0]}` is checked."
            if checks
            else f"Trace the main execution path inside `{sym}` ({span}) and name what it returns."
        )
        return [q1, q2]

    if tier == CognitiveTier.DESIGN_RATIONALE:
        q1 = f"In `{sym}` ({span}), why are the checks or helper calls structured in this order?"
        q2 = (
            f"Looking at `{sym}` ({span}), why does it delegate work to `{calls[0]}` rather than keeping everything inline?"
            if calls
            else f"What design choice is visible in the parameters and structure of `{sym}` ({span})?"
        )
        return [q1, q2]

    if tier == CognitiveTier.EDGE_CASE:
        q1 = f"What happens in `{sym}` ({span}) if an input is empty, invalid, or triggers an error path?"
        q2 = (
            f"Look at `{sym}` ({span}): if `{checks[0]}` is false or unexpected input arrives, what does the function do?"
            if checks
            else f"Identify a boundary condition or failure case in `{sym}` ({span}) and trace its outcome."
        )
        return [q1, q2]

    # MODIFICATION_CHALLENGE
    q1 = f"How would you safely extend `{sym}` ({span}) to handle an additional validation rule without breaking existing callers?"
    q2 = f"If you needed to add logging or error handling around `{sym}` ({span}), where would you place it and what must stay unchanged?"
    return [q1, q2]


def build_question_pool_and_matrix(
    *,
    analysis: RepoAnalysisOutput,
    profiles_by_key: dict[tuple[str, str], FunctionFactProfile],
    facts_by_id: dict[str, FactRecord],
    seed: int,
) -> tuple[list[str], list[CoverageCell], list[ExamQuestionRecord]]:
    """Build up to 5 modules, initial coverage grid, and a seeded pool (>= 2 questions per cell)."""
    selected = select_hotspot_modules(analysis, max_modules=MAX_MODULES)
    modules = [mod for mod, _ in selected]

    cells: list[CoverageCell] = [
        CoverageCell(module=mod, tier=tier, status=CellStatus.NOT_ASKED)
        for mod in modules
        for tier in TIER_ORDER
    ]

    rng = random.Random(seed)
    pool: list[ExamQuestionRecord] = []
    q_counter = 0

    for mod, hotspot in selected:
        profile = profiles_by_key.get((hotspot.file_path, hotspot.symbol_name))
        plain_english = (
            profile.plain_english_summary
            if profile is not None
            else f"This code defines `{hotspot.symbol_name}` in `{hotspot.file_path}` (lines {hotspot.start_line}–{hotspot.end_line})."
        )
        key_points, good_answer, hints = _build_key_points_and_facts(hotspot, profile)

        # Server validation rule (Section 11): ensure all key_point fact_ids exist & lines valid
        validated_kps = [kp for kp in key_points if kp.fact_id in facts_by_id]
        if hotspot.start_line < 1 or hotspot.end_line < hotspot.start_line or hotspot.end_line > hotspot.line_count:
            continue

        for tier in TIER_ORDER:
            variants = _question_variants_for_tier(hotspot, tier, profile)
            # Shuffle variants per session seed so two students on same repo get different question sets
            ordered_variants = list(variants)
            rng.shuffle(ordered_variants)
            for v_idx, text in enumerate(ordered_variants, start=1):
                q_counter += 1
                pool.append(
                    ExamQuestionRecord(
                        question_id=f"eq_{q_counter}",
                        round=1,
                        module=mod,
                        function_name=hotspot.symbol_name,
                        tier=tier,
                        text=text,
                        plain_english=plain_english,
                        key_points=validated_kps,
                        good_answer=good_answer,
                        hints=hints,
                        file=hotspot.file_path,
                        start=hotspot.start_line,
                        end=hotspot.end_line,
                        snippet=hotspot.snippet,
                    )
                )

    return modules, cells, pool


def classify_cell_status(answer: AnswerRecord) -> CellStatus:
    if answer.status == AnswerJobStatus.NEEDS_REVIEW or answer.score is None or answer.score.ai_total is None:
        return CellStatus.NEEDS_REVIEW
    score_val = answer.score.judge_total if answer.score.judge_total is not None else answer.score.ai_total
    if score_val is None:
        return CellStatus.NEEDS_REVIEW
    if score_val >= 7.0:
        return CellStatus.STRONG
    if score_val >= 5.0:
        return CellStatus.PARTIAL
    return CellStatus.WEAK


def select_next_question(
    exam: ExamSessionRecord,
    *,
    round_number: int,
    round_remaining_seconds: int,
) -> ExamQuestionRecord | None:
    """Choose the next unasked question using coverage, last answer score, and time budget (Section 5)."""
    if round_remaining_seconds < MIN_SECONDS_TO_START_QUESTION:
        return None

    round_answers = [a for a in exam.answers if a.round == round_number]
    target_cap = ROUND1_TARGET_QUESTIONS if round_number == 1 else ROUND2_TARGET_QUESTIONS
    if len(round_answers) >= target_cap:
        return None

    asked_ids = set(exam.asked_question_ids)
    available = [q for q in exam.question_pool if q.question_id not in asked_ids]
    if not available:
        return None

    # Track module states
    module_cells: dict[str, list[CoverageCell]] = {m: [] for m in exam.modules}
    for cell in exam.coverage_cells:
        module_cells.setdefault(cell.module, []).append(cell)

    untouched_modules = [
        m for m in exam.modules if all(c.status == CellStatus.NOT_ASKED for c in module_cells.get(m, []))
    ]
    weak_or_review_modules = [
        m
        for m in exam.modules
        if any(c.status in {CellStatus.WEAK, CellStatus.NEEDS_REVIEW} for c in module_cells.get(m, []))
        and m not in untouched_modules
    ]

    # Determine target tier from last answer in this round (or overall)
    last_answer = round_answers[-1] if round_answers else (exam.answers[-1] if exam.answers else None)
    last_q = (
        next((q for q in exam.question_pool if q.question_id == last_answer.question_id), None)
        if last_answer is not None
        else None
    )

    rng = random.Random(exam.seed + len(exam.asked_question_ids) + round_number * 101)

    if last_answer is None:
        preferred_tiers = [CognitiveTier.CODE_WALKTHROUGH, CognitiveTier.DESIGN_RATIONALE]
    else:
        status = classify_cell_status(last_answer)
        if status == CellStatus.STRONG:
            preferred_tiers = [
                CognitiveTier.EDGE_CASE,
                CognitiveTier.MODIFICATION_CHALLENGE,
                CognitiveTier.DESIGN_RATIONALE,
            ]
        elif status == CellStatus.WEAK:
            preferred_tiers = [
                CognitiveTier.CODE_WALKTHROUGH,
                CognitiveTier.DESIGN_RATIONALE,
            ]
        else:
            last_tier = last_q.tier if last_q is not None else CognitiveTier.CODE_WALKTHROUGH
            preferred_tiers = [last_tier, *[t for t in TIER_ORDER if t != last_tier]]

    # Module priority:
    # Rule: "no module repeats while another is untouched"
    # Round 2: aims first at modules that were weak or never asked in Round 1.
    if round_number == 2:
        candidate_module_order = [
            *untouched_modules,
            *weak_or_review_modules,
            *[m for m in exam.modules if m not in untouched_modules and m not in weak_or_review_modules],
        ]
    else:
        # In Round 1, avoid repeating last module if any other module is available, and untouched always first
        last_mod = last_q.module if last_q is not None else None
        remaining_mods = [m for m in exam.modules if m not in untouched_modules and m != last_mod]
        candidate_module_order = [*untouched_modules, *remaining_mods]
        if last_mod and last_mod not in candidate_module_order:
            candidate_module_order.append(last_mod)

    # Search for an unasked cell matching module priority + preferred tier
    for mod in candidate_module_order:
        not_asked_tiers = {
            c.tier for c in module_cells.get(mod, []) if c.status == CellStatus.NOT_ASKED
        }
        for tier in preferred_tiers:
            if tier not in not_asked_tiers and untouched_modules:
                continue
            matches = [q for q in available if q.module == mod and q.tier == tier]
            if matches:
                chosen = rng.choice(matches)
                return chosen.model_copy(update={"round": round_number})

        # Fallback to any unasked question in this module
        mod_matches = [q for q in available if q.module == mod]
        if mod_matches:
            chosen = rng.choice(mod_matches)
            return chosen.model_copy(update={"round": round_number})

    chosen = rng.choice(available)
    return chosen.model_copy(update={"round": round_number})


def compute_round1_decision(
    answers: Sequence[AnswerRecord],
    *,
    pass_mark: float = 6.0,
) -> Round1Decision:
    """Apply Section 7.1 Round 1 gate rules including Needs-Human-Review bounds check."""
    r1 = [a for a in answers if a.round == 1]
    if not r1:
        return Round1Decision.NOT_PASSED

    min_scores: list[float] = []
    max_scores: list[float] = []
    for ans in r1:
        score_obj = ans.score
        if score_obj is None:
            min_scores.append(0.0)
            max_scores.append(10.0)
            continue
        effective = score_obj.judge_total if score_obj.judge_total is not None else score_obj.ai_total
        if effective is None or (score_obj.light == TrafficLight.GREY and score_obj.judge_total is None):
            min_scores.append(0.0)
            max_scores.append(10.0)
        else:
            min_scores.append(effective)
            max_scores.append(effective)

    min_avg = sum(min_scores) / len(min_scores)
    max_avg = sum(max_scores) / len(max_scores)

    if min_avg >= pass_mark and max_avg >= pass_mark:
        return Round1Decision.PASSED
    if min_avg < pass_mark and max_avg < pass_mark:
        return Round1Decision.NOT_PASSED
    return Round1Decision.WAITING
