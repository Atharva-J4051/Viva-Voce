"""Grounded viva question planner with strict validation, single retry, and deterministic fallback."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any, Protocol

from pydantic import Field, ValidationError

from app.services.viva.evidence_validator import (
    ensure_valid_code_evidence,
    validate_code_evidence,
)
from app.services.viva.models import (
    CodeEvidence,
    CodeHotspot,
    CognitiveTier,
    RepoAnalysisOutput,
    StrictModel,
    VivaQuestion,
)

_TIER_ORDER: tuple[CognitiveTier, ...] = (
    CognitiveTier.CODE_WALKTHROUGH,
    CognitiveTier.DESIGN_RATIONALE,
    CognitiveTier.EDGE_CASE,
    CognitiveTier.MODIFICATION_CHALLENGE,
)


class QuestionPlannerLLM(Protocol):
    """Provider-agnostic injectable interface for structured question generation."""

    def generate_questions(
        self,
        *,
        repo_url: str,
        hotspots: list[CodeHotspot],
        target_count: int,
        allowed_tiers: list[CognitiveTier],
        previous_errors: list[str] | None = None,
    ) -> str | Mapping[str, Any]:
        """Return structured JSON/dict containing a 'questions' list."""


class LLMQuestionDraft(StrictModel):
    """Strict schema for a single LLM-proposed question before server grounding checks."""

    cognitive_tier: CognitiveTier
    prompt: str = Field(..., min_length=1)
    evidence: CodeEvidence
    expected_concepts: list[str] = Field(..., min_length=1)


class LLMQuestionPlanPayload(StrictModel):
    """Strict schema for the full LLM question-planner response (no hidden reasoning)."""

    questions: list[LLMQuestionDraft] = Field(..., min_length=1)


class QuestionPlanResult(StrictModel):
    """Outcome of planning grounded viva questions from RepoAnalysisOutput."""

    sufficient_evidence: bool
    questions: list[VivaQuestion] = Field(default_factory=list)
    used_fallback: bool = False
    llm_attempts: int = Field(default=0, ge=0, le=2)
    warnings: list[str] = Field(default_factory=list)
    insufficient_evidence_reason: str | None = None


def _normalize_prompt(prompt: str) -> str:
    return re.sub(r"\s+", " ", prompt.strip().lower())


def _collect_valid_hotspots(analysis: RepoAnalysisOutput) -> list[CodeHotspot]:
    """Return unique hotspots ordered by hotspot_score descending."""
    counts: dict[str, int] = {}
    for hs in analysis.hotspots:
        counts[hs.hotspot_id] = counts.get(hs.hotspot_id, 0) + 1

    unique = [hs for hs in analysis.hotspots if counts[hs.hotspot_id] == 1]
    return sorted(unique, key=lambda hs: hs.hotspot_score, reverse=True)


def _parse_llm_payload(raw_output: str | Mapping[str, Any]) -> LLMQuestionPlanPayload:
    if isinstance(raw_output, str):
        parsed = json.loads(raw_output)
    elif isinstance(raw_output, Mapping):
        parsed = dict(raw_output)
    else:
        raise TypeError("LLM output must be a JSON string or mapping.")
    return LLMQuestionPlanPayload.model_validate(parsed)


def _validate_and_filter_llm_questions(
    payload: LLMQuestionPlanPayload,
    analysis: RepoAnalysisOutput,
    *,
    min_questions: int,
    max_questions: int,
) -> tuple[list[VivaQuestion], list[str]]:
    """Validate LLM questions against real evidence and reject duplicates/repetition."""
    errors: list[str] = []
    accepted_drafts: list[LLMQuestionDraft] = []
    seen_prompts: set[str] = set()
    seen_hotspot_tiers: set[tuple[str, CognitiveTier]] = set()
    seen_hotspots: set[str] = set()

    for idx, draft in enumerate(payload.questions, start=1):
        ev_result = validate_code_evidence(
            draft.evidence,
            analysis,
            expected_repo_url=analysis.repo_url,
        )
        if not ev_result.is_valid or ev_result.evidence is None:
            errors.append(f"Question #{idx} failed evidence validation: {'; '.join(ev_result.errors)}")
            continue

        norm_prompt = _normalize_prompt(draft.prompt)
        if norm_prompt in seen_prompts:
            errors.append(f"Question #{idx} dropped as duplicate prompt.")
            continue

        pair = (ev_result.evidence.hotspot_id, draft.cognitive_tier)
        if pair in seen_hotspot_tiers:
            errors.append(
                f"Question #{idx} dropped for repeating tier {draft.cognitive_tier.value!r} "
                f"on hotspot {ev_result.evidence.hotspot_id!r}."
            )
            continue

        concepts = [c.strip() for c in draft.expected_concepts if c.strip()]
        if not concepts:
            errors.append(f"Question #{idx} dropped due to empty expected_concepts.")
            continue

        seen_prompts.add(norm_prompt)
        seen_hotspot_tiers.add(pair)
        seen_hotspots.add(ev_result.evidence.hotspot_id)
        accepted_drafts.append(
            LLMQuestionDraft(
                cognitive_tier=draft.cognitive_tier,
                prompt=draft.prompt,
                evidence=ev_result.evidence,
                expected_concepts=concepts,
            )
        )
        if len(accepted_drafts) >= max_questions:
            break

    if len(accepted_drafts) < min_questions:
        errors.append(
            f"Only {len(accepted_drafts)} valid non-repetitive questions remained; "
            f"need at least {min_questions}."
        )
        return [], errors

    if len(seen_hotspots) < min_questions:
        errors.append(
            f"Questions covered only {len(seen_hotspots)} distinct hotspot(s); "
            f"need at least {min_questions} distinct hotspots."
        )
        return [], errors

    questions = [
        VivaQuestion(
            question_id=f"q_{order}",
            order=order,
            cognitive_tier=draft.cognitive_tier,
            prompt=draft.prompt,
            evidence=draft.evidence,
            expected_concepts=draft.expected_concepts,
        )
        for order, draft in enumerate(accepted_drafts, start=1)
    ]
    return questions, errors


def _build_deterministic_prompt(hotspot: CodeHotspot, tier: CognitiveTier) -> str:
    location = f"`{hotspot.symbol_name}` (`{hotspot.file_path}`, lines {hotspot.start_line}-{hotspot.end_line})"
    if tier == CognitiveTier.CODE_WALKTHROUGH:
        return f"In {location}, walk through the execution flow step by step based on the shown code."
    if tier == CognitiveTier.DESIGN_RATIONALE:
        return (
            f"Looking only at {location}, explain the visible structure or implementation choice "
            f"and the role it plays in this function or class."
        )
    if tier == CognitiveTier.EDGE_CASE:
        return (
            f"In {location}, how does the shown implementation handle invalid, empty, or boundary inputs, "
            f"and what failure paths exist?"
        )
    return (
        f"In {location}, how would you safely extend or modify this behavior while keeping "
        f"the existing logic intact?"
    )


def _build_deterministic_concepts(hotspot: CodeHotspot, tier: CognitiveTier) -> list[str]:
    concepts: list[str] = [f"behavior of {hotspot.symbol_name} in {hotspot.file_path}"]
    for reason in hotspot.hotspot_reasons[:2]:
        cleaned = reason.strip()
        if cleaned:
            concepts.append(cleaned)
    for dep in hotspot.dependencies[:2]:
        cleaned = dep.strip()
        if cleaned:
            concepts.append(f"role of {cleaned}")

    tier_concept = {
        CognitiveTier.CODE_WALKTHROUGH: "step-by-step control flow and return/error path",
        CognitiveTier.DESIGN_RATIONALE: "visible code structure and trade-offs",
        CognitiveTier.EDGE_CASE: "boundary conditions, error paths, or invalid input handling",
        CognitiveTier.MODIFICATION_CHALLENGE: "safe extension points and regression risks",
    }[tier]
    concepts.append(tier_concept)
    return list(dict.fromkeys(concepts))


def _choose_fallback_assignments(
    hotspots: list[CodeHotspot],
    target_count: int,
) -> list[tuple[CodeHotspot, CognitiveTier]]:
    """Assign distinct hotspots to distinct cognitive tiers, honoring suggested_tiers first."""
    selected: list[tuple[CodeHotspot, CognitiveTier]] = []
    used_hotspots: set[str] = set()
    used_tiers: set[CognitiveTier] = set()

    # Pass 1: match suggested_tiers to cover as many distinct tiers as possible.
    for tier in _TIER_ORDER:
        if len(selected) >= target_count:
            break
        for hs in hotspots:
            if hs.hotspot_id in used_hotspots:
                continue
            if tier in hs.suggested_tiers:
                selected.append((hs, tier))
                used_hotspots.add(hs.hotspot_id)
                used_tiers.add(tier)
                break

    # Pass 2: fill remaining slots using unused hotspots and remaining cognitive tiers.
    remaining_tiers = [tier for tier in _TIER_ORDER if tier not in used_tiers]
    for hs in hotspots:
        if len(selected) >= target_count:
            break
        if hs.hotspot_id in used_hotspots:
            continue
        tier = remaining_tiers.pop(0) if remaining_tiers else (
            hs.suggested_tiers[0] if hs.suggested_tiers else CognitiveTier.CODE_WALKTHROUGH
        )
        selected.append((hs, tier))
        used_hotspots.add(hs.hotspot_id)
        used_tiers.add(tier)

    return selected


def _build_deterministic_questions(
    hotspots: list[CodeHotspot],
    analysis: RepoAnalysisOutput,
    *,
    target_count: int,
) -> list[VivaQuestion]:
    assignments = _choose_fallback_assignments(hotspots, target_count)
    questions: list[VivaQuestion] = []
    for order, (hotspot, tier) in enumerate(assignments, start=1):
        evidence = ensure_valid_code_evidence(
            CodeEvidence(
                hotspot_id=hotspot.hotspot_id,
                file_path=hotspot.file_path,
                symbol_name=hotspot.symbol_name,
                start_line=hotspot.start_line,
                end_line=hotspot.end_line,
                snippet=hotspot.snippet,
            ),
            analysis,
            expected_repo_url=analysis.repo_url,
        )
        questions.append(
            VivaQuestion(
                question_id=f"q_{order}",
                order=order,
                cognitive_tier=tier,
                prompt=_build_deterministic_prompt(hotspot, tier),
                evidence=evidence,
                expected_concepts=_build_deterministic_concepts(hotspot, tier),
            )
        )
    return questions


def plan_viva_questions(
    analysis: RepoAnalysisOutput,
    *,
    llm_client: QuestionPlannerLLM | None = None,
    min_questions: int = 3,
    max_questions: int = 4,
) -> QuestionPlanResult:
    """Plan at least `min_questions` grounded VivaQuestions from RepoAnalysisOutput."""
    if min_questions < 1 or max_questions < min_questions:
        raise ValueError("Require 1 <= min_questions <= max_questions.")

    warnings = list(analysis.warnings)
    valid_hotspots = _collect_valid_hotspots(analysis)

    if len(valid_hotspots) < min_questions:
        reason = (
            f"Insufficient code evidence: found {len(valid_hotspots)} valid unique hotspot(s), "
            f"but at least {min_questions} are required for a grounded viva."
        )
        if reason not in warnings:
            warnings.append(reason)
        return QuestionPlanResult(
            sufficient_evidence=False,
            questions=[],
            used_fallback=False,
            llm_attempts=0,
            warnings=warnings,
            insufficient_evidence_reason=reason,
        )

    target_count = min(max_questions, len(valid_hotspots))
    available_tiers = _determine_supported_tiers(valid_hotspots)

    if llm_client is not None:
        previous_errors: list[str] | None = None
        for attempt in range(1, 3):
            try:
                raw = llm_client.generate_questions(
                    repo_url=analysis.repo_url,
                    hotspots=valid_hotspots,
                    target_count=target_count,
                    allowed_tiers=available_tiers,
                    previous_errors=previous_errors,
                )
                payload = _parse_llm_payload(raw)
                questions, validation_errors = _validate_and_filter_llm_questions(
                    payload,
                    analysis,
                    min_questions=min_questions,
                    max_questions=max_questions,
                )
                if questions:
                    if validation_errors:
                        warnings.extend(validation_errors)
                    return QuestionPlanResult(
                        sufficient_evidence=True,
                        questions=questions,
                        used_fallback=False,
                        llm_attempts=attempt,
                        warnings=warnings,
                    )
                previous_errors = validation_errors
            except Exception as exc:
                previous_errors = [f"Attempt {attempt} failed: {exc}"]

        warnings.append(
            "LLM question generation failed validation after 1 retry; using deterministic grounded fallback."
        )
        fallback_questions = _build_deterministic_questions(
            valid_hotspots,
            analysis,
            target_count=target_count,
        )
        return QuestionPlanResult(
            sufficient_evidence=True,
            questions=fallback_questions,
            used_fallback=True,
            llm_attempts=2,
            warnings=warnings,
        )

    fallback_questions = _build_deterministic_questions(
        valid_hotspots,
        analysis,
        target_count=target_count,
    )
    return QuestionPlanResult(
        sufficient_evidence=True,
        questions=fallback_questions,
        used_fallback=True,
        llm_attempts=0,
        warnings=warnings,
    )


def _determine_supported_tiers(hotspots: Sequence[CodeHotspot]) -> list[CognitiveTier]:
    suggested = {tier for hs in hotspots for tier in hs.suggested_tiers}
    if suggested:
        ordered = [tier for tier in _TIER_ORDER if tier in suggested]
        if len(ordered) >= min(len(hotspots), len(_TIER_ORDER)):
            return ordered
    return list(_TIER_ORDER)
