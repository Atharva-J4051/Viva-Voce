"""Final 4-dimension VivaReport builder with strict schema validation and conservative fallback."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Protocol
from urllib.parse import urlparse

from pydantic import Field

from app.services.viva.models import (
    AnswerEvaluation,
    AssessmentLabel,
    CodeReference,
    CognitiveTier,
    QuestionTurn,
    RubricDimension,
    RubricDimensionScore,
    StrictModel,
    TranscriptEntry,
    VivaQuestion,
    VivaReport,
)
from app.services.viva.session_engine import build_transcript

_DIMENSION_LABELS: dict[RubricDimension, str] = {
    RubricDimension.CONCEPTUAL_CLARITY: "Conceptual Clarity",
    RubricDimension.ARCHITECTURAL_REASONING: "Architectural Reasoning",
    RubricDimension.CODE_COMPREHENSION: "Code Comprehension",
    RubricDimension.EDGE_CASE_AWARENESS: "Edge-Case Awareness",
}

_TIER_TO_DIMENSIONS: dict[CognitiveTier, tuple[RubricDimension, ...]] = {
    CognitiveTier.CODE_WALKTHROUGH: (
        RubricDimension.CODE_COMPREHENSION,
        RubricDimension.CONCEPTUAL_CLARITY,
    ),
    CognitiveTier.DESIGN_RATIONALE: (
        RubricDimension.ARCHITECTURAL_REASONING,
        RubricDimension.CONCEPTUAL_CLARITY,
    ),
    CognitiveTier.EDGE_CASE: (
        RubricDimension.EDGE_CASE_AWARENESS,
        RubricDimension.CODE_COMPREHENSION,
    ),
    CognitiveTier.MODIFICATION_CHALLENGE: (
        RubricDimension.ARCHITECTURAL_REASONING,
        RubricDimension.EDGE_CASE_AWARENESS,
    ),
}

_PROHIBITED_CLAIM_PATTERNS = (
    re.compile(r"\bcheat(ed|ing|er)?\b", re.IGNORECASE),
    re.compile(r"\bplagiari(sm|zed|sed|ze|se)\b", re.IGNORECASE),
    re.compile(r"\bdid not write\b", re.IGNORECASE),
    re.compile(r"\bproves?\s+authorship\b", re.IGNORECASE),
    re.compile(r"\bnot\s+the\s+author\b", re.IGNORECASE),
)

_STANDARD_LIMITATIONS: tuple[str, ...] = (
    "Only supported and tested source languages were analyzed.",
    "Static code analysis cannot execute the repository or verify runtime behavior.",
    "LLM-generated questions, evaluations, and rubric scores can contain errors and require human review.",
    "Viva comprehension results do not prove code authorship or detect cheating.",
)

_HUMAN_REVIEW_NOTE = (
    "Prototype assessment for educational support only. A human instructor or reviewer "
    "should inspect the transcript and cited code lines before making any grading decision. "
    "Demonstrated comprehension does not prove authorship or misconduct."
)


class ReportLLM(Protocol):
    """Provider-agnostic injectable interface for generating rubric assessments."""

    def generate_report_assessment(
        self,
        *,
        session_id: str,
        repo_url: str,
        questions: list[VivaQuestion],
        turns: list[QuestionTurn],
        transcript: list[TranscriptEntry],
        previous_errors: list[str] | None = None,
    ) -> str | Mapping[str, Any]:
        """Return structured JSON/dict with 'overall_summary' and 'rubric' (4 dimensions)."""


class LLMReportAssessmentPayload(StrictModel):
    """Strict schema for LLM-generated rubric scores and summary (no hidden reasoning)."""

    overall_summary: str = Field(..., min_length=1)
    rubric: list[RubricDimensionScore] = Field(..., min_length=4, max_length=4)


def _repo_display_name(repo_url: str) -> str:
    path = urlparse(repo_url).path.strip("/")
    return path or repo_url


def _has_prohibited_claim(text: str) -> bool:
    return any(pattern.search(text) for pattern in _PROHIBITED_CLAIM_PATTERNS)


def _validate_completed_turns(
    questions: list[VivaQuestion],
    turns: list[QuestionTurn],
) -> None:
    if not questions:
        raise ValueError("Cannot build a VivaReport without at least one question.")
    if len(turns) != len(questions):
        raise ValueError(
            f"All questions must be answered before building a report: "
            f"got {len(turns)} turn(s) for {len(questions)} question(s)."
        )
    for question, turn in zip(questions, turns):
        if turn.question_id != question.question_id:
            raise ValueError(
                f"Turn question_id {turn.question_id!r} does not match {question.question_id!r}."
            )
        if turn.main_answer is None or turn.main_evaluation is None:
            raise ValueError(f"Question {question.question_id!r} is missing its main answer or evaluation.")
        if turn.followup is not None and (
            turn.followup_answer is None or turn.followup_evaluation is None
        ):
            raise ValueError(
                f"Follow-up {turn.followup.followup_id!r} must be answered and evaluated before report generation."
            )


def _build_allowed_refs_and_evidence(
    questions: list[VivaQuestion],
    turns: list[QuestionTurn],
) -> tuple[set[str], dict[tuple[str, str], list[tuple[int, int]]], dict[str, CodeReference]]:
    allowed_refs: set[str] = set()
    allowed_intervals: dict[tuple[str, str], list[tuple[int, int]]] = {}
    ref_to_code: dict[str, CodeReference] = {}
    for question, turn in zip(questions, turns):
        allowed_refs.add(question.question_id)
        ref_to_code[question.question_id] = CodeReference(
            file_path=question.evidence.file_path,
            symbol_name=question.evidence.symbol_name,
            start_line=question.evidence.start_line,
            end_line=question.evidence.end_line,
        )
        if turn.followup is not None:
            allowed_refs.add(turn.followup.followup_id)
            ref_to_code[turn.followup.followup_id] = CodeReference(
                file_path=turn.followup.evidence.file_path,
                symbol_name=turn.followup.evidence.symbol_name,
                start_line=turn.followup.evidence.start_line,
                end_line=turn.followup.evidence.end_line,
            )
        for ev in (
            [question.evidence, turn.followup.evidence]
            if turn.followup is not None
            else [question.evidence]
        ):
            key = (ev.file_path, ev.symbol_name)
            interval = (ev.start_line, ev.end_line)
            intervals = allowed_intervals.setdefault(key, [])
            if interval not in intervals:
                intervals.append(interval)
    return allowed_refs, allowed_intervals, ref_to_code


def _resolve_code_evidence_from_refs(
    transcript_refs: list[str],
    ref_to_code: Mapping[str, CodeReference],
) -> list[CodeReference]:
    """Derive deduplicated verified CodeReference items from cited transcript refs."""
    resolved: list[CodeReference] = []
    seen_keys: set[tuple[str, str, int, int]] = set()
    for ref in transcript_refs:
        code_ref = ref_to_code.get(ref)
        if code_ref is None:
            continue
        key = (
            code_ref.file_path,
            code_ref.symbol_name,
            code_ref.start_line,
            code_ref.end_line,
        )
        if key not in seen_keys:
            seen_keys.add(key)
            resolved.append(code_ref)
    return resolved


def _validate_llm_report_payload(
    raw_output: str | Mapping[str, Any],
    *,
    allowed_refs: set[str],
    allowed_intervals: dict[tuple[str, str], list[tuple[int, int]]],
    ref_to_code: Mapping[str, CodeReference] | None = None,
) -> LLMReportAssessmentPayload:
    if isinstance(raw_output, str):
        parsed = json.loads(raw_output)
    elif isinstance(raw_output, Mapping):
        parsed = dict(raw_output)
    else:
        raise TypeError("LLM report output must be a JSON string or mapping.")

    payload = LLMReportAssessmentPayload.model_validate(parsed)

    dimensions = [item.dimension for item in payload.rubric]
    if len(set(dimensions)) != 4 or set(dimensions) != set(RubricDimension):
        raise ValueError("LLM rubric must contain all 4 unique RubricDimension values.")

    if _has_prohibited_claim(payload.overall_summary):
        raise ValueError("overall_summary must not claim cheating or authorship.")

    normalized_rubric: list[RubricDimensionScore] = []
    for item in payload.rubric:
        if _has_prohibited_claim(item.rationale):
            raise ValueError(f"Rubric rationale for {item.dimension.value!r} contains prohibited claim.")
        for ref in item.transcript_refs:
            if ref not in allowed_refs:
                raise ValueError(f"Unknown transcript_ref {ref!r} in rubric dimension {item.dimension.value!r}.")
        for code_ref in item.code_evidence:
            key = (code_ref.file_path, code_ref.symbol_name)
            if key not in allowed_intervals:
                raise ValueError(
                    f"Unverified code_evidence {code_ref.file_path}:{code_ref.symbol_name} "
                    f"in rubric dimension {item.dimension.value!r}."
                )
            intervals = allowed_intervals[key]
            if not any(
                span_start <= code_ref.start_line and code_ref.end_line <= span_end
                for span_start, span_end in intervals
            ):
                raise ValueError(
                    f"Code line range {code_ref.start_line}-{code_ref.end_line} is not contained in "
                    f"any verified interval {intervals} for {code_ref.file_path}:{code_ref.symbol_name}."
                )

        if not item.insufficient_evidence and not item.code_evidence:
            grounded_refs = (
                _resolve_code_evidence_from_refs(item.transcript_refs, ref_to_code)
                if ref_to_code is not None
                else []
            )
            if not grounded_refs:
                raise ValueError(
                    f"Rubric dimension {item.dimension.value!r} has insufficient_evidence=False "
                    "but provided neither code_evidence nor resolvable transcript_refs."
                )
            item = item.model_copy(update={"code_evidence": grounded_refs})

        normalized_rubric.append(item)

    return payload.model_copy(update={"rubric": normalized_rubric})


def _score_turn_outcome(turn: QuestionTurn) -> int | None:
    """Map one completed turn to 1..4 if assessable, or None if not_assessable."""
    assert turn.main_evaluation is not None
    main_label = turn.main_evaluation.assessment_label
    fu_eval: AnswerEvaluation | None = turn.followup_evaluation

    if fu_eval is not None:
        fu_label = fu_eval.assessment_label
        if fu_label == AssessmentLabel.SUFFICIENT:
            return 3
        if fu_label in {AssessmentLabel.INCOMPLETE, AssessmentLabel.VAGUE}:
            return 2
        if fu_label in {AssessmentLabel.INCONSISTENT, AssessmentLabel.INCORRECT}:
            return 1
        # Follow-up was not_assessable; fall back to whether main had assessable partial info.
        if main_label in {AssessmentLabel.INCOMPLETE, AssessmentLabel.VAGUE}:
            return 2
        if main_label in {AssessmentLabel.INCONSISTENT, AssessmentLabel.INCORRECT}:
            return 1
        return None

    if main_label == AssessmentLabel.SUFFICIENT:
        return 4
    if main_label in {AssessmentLabel.INCOMPLETE, AssessmentLabel.VAGUE}:
        return 2
    if main_label in {AssessmentLabel.INCONSISTENT, AssessmentLabel.INCORRECT}:
        return 1
    return None


def _build_deterministic_dimension_score(
    dimension: RubricDimension,
    questions: list[VivaQuestion],
    turns: list[QuestionTurn],
) -> RubricDimensionScore:
    label = _DIMENSION_LABELS[dimension]
    relevant_pairs = [
        (q, t)
        for q, t in zip(questions, turns)
        if dimension in _TIER_TO_DIMENSIONS.get(q.cognitive_tier, ())
    ]
    # Conceptual clarity and code comprehension can also draw on general answered turns
    # only if no tier-specific question existed, keeping architectural/edge-case strict.
    if not relevant_pairs and dimension in {
        RubricDimension.CONCEPTUAL_CLARITY,
        RubricDimension.CODE_COMPREHENSION,
    }:
        relevant_pairs = list(zip(questions, turns))

    if not relevant_pairs:
        return RubricDimensionScore(
            dimension=dimension,
            label=label,
            score=0,
            insufficient_evidence=True,
            rationale=f"Insufficient evidence: no {label.lower()} questions were asked in this viva.",
            transcript_refs=[],
            code_evidence=[],
        )

    turn_scores: list[int] = []
    refs: list[str] = []
    code_refs: list[CodeReference] = []
    seen_code_keys: set[tuple[str, str, int, int]] = set()
    summaries: list[str] = []

    for question, turn in relevant_pairs:
        refs.append(question.question_id)
        if turn.followup is not None and turn.followup_answer is not None:
            refs.append(turn.followup.followup_id)

        ev = question.evidence
        code_key = (ev.file_path, ev.symbol_name, ev.start_line, ev.end_line)
        if code_key not in seen_code_keys:
            seen_code_keys.add(code_key)
            code_refs.append(
                CodeReference(
                    file_path=ev.file_path,
                    symbol_name=ev.symbol_name,
                    start_line=ev.start_line,
                    end_line=ev.end_line,
                )
            )

        score = _score_turn_outcome(turn)
        if score is not None:
            turn_scores.append(score)
            eval_to_cite = turn.followup_evaluation or turn.main_evaluation
            if eval_to_cite is not None:
                summaries.append(f"{question.question_id} ({ev.symbol_name}): {eval_to_cite.comprehension_summary}")

    if not turn_scores:
        return RubricDimensionScore(
            dimension=dimension,
            label=label,
            score=0,
            insufficient_evidence=True,
            rationale=(
                f"Insufficient assessable evidence for {label.lower()} across "
                f"{', '.join(refs)}."
            ),
            transcript_refs=refs,
            code_evidence=code_refs,
        )

    avg_score = round(sum(turn_scores) / len(turn_scores))
    clamped_score = max(1, min(4, avg_score))
    rationale = " ".join(summaries[:2])
    if dimension == RubricDimension.CODE_COMPREHENSION:
        rationale = f"{rationale} Comprehension score does not prove authorship."

    return RubricDimensionScore(
        dimension=dimension,
        label=label,
        score=clamped_score,
        insufficient_evidence=False,
        rationale=rationale,
        transcript_refs=refs,
        code_evidence=code_refs,
    )


def _build_deterministic_assessment(
    repo_url: str,
    questions: list[VivaQuestion],
    turns: list[QuestionTurn],
) -> LLMReportAssessmentPayload:
    rubric = [
        _build_deterministic_dimension_score(dim, questions, turns)
        for dim in (
            RubricDimension.CONCEPTUAL_CLARITY,
            RubricDimension.ARCHITECTURAL_REASONING,
            RubricDimension.CODE_COMPREHENSION,
            RubricDimension.EDGE_CASE_AWARENESS,
        )
    ]
    assessable = [item.score for item in rubric if not item.insufficient_evidence]
    repo_name = _repo_display_name(repo_url)
    if not assessable:
        summary = (
            f"For repository `{repo_name}`, insufficient assessable evidence was captured across "
            f"the completed questions; human review of the transcript is required."
        )
    else:
        avg = sum(assessable) / len(assessable)
        if avg >= 3.5:
            level = "strong"
        elif avg >= 2.5:
            level = "mostly clear"
        elif avg >= 1.5:
            level = "partial"
        else:
            level = "limited"
        summary = (
            f"For repository `{repo_name}`, the student demonstrated {level} comprehension across "
            f"{len(assessable)} assessable rubric dimension(s) grounded in {len(questions)} question(s)."
        )
    return LLMReportAssessmentPayload(overall_summary=summary, rubric=rubric)


def _merge_limitations(analysis_warnings: list[str] | None) -> list[str]:
    merged: list[str] = []
    for item in [*(analysis_warnings or []), *_STANDARD_LIMITATIONS]:
        cleaned = item.strip()
        if cleaned and cleaned not in merged:
            merged.append(cleaned)
    return merged


def build_viva_report(
    *,
    session_id: str,
    repo_url: str,
    questions: list[VivaQuestion],
    turns: list[QuestionTurn],
    transcript: list[TranscriptEntry] | None = None,
    analysis_warnings: list[str] | None = None,
    llm_client: ReportLLM | None = None,
) -> VivaReport:
    """Build a strictly validated 4-dimension VivaReport with 1-retry LLM support and fallback."""
    _validate_completed_turns(questions, turns)

    final_transcript = transcript
    if final_transcript is None:
        from app.services.viva.models import SessionStatus, VivaSession

        now = datetime.now(timezone.utc)
        temp_session = VivaSession(
            session_id=session_id,
            repo_url=repo_url,
            status=SessionStatus.IN_PROGRESS,
            created_at=now,
            updated_at=now,
            questions=questions,
            current_question_index=len(questions) - 1,
            turns=turns,
            report=None,
        )
        final_transcript = build_transcript(temp_session)

    allowed_refs, allowed_intervals, ref_to_code = _build_allowed_refs_and_evidence(questions, turns)
    assessment: LLMReportAssessmentPayload | None = None
    warnings = list(analysis_warnings or [])

    if llm_client is not None:
        previous_errors: list[str] | None = None
        for attempt in range(1, 3):
            try:
                raw = llm_client.generate_report_assessment(
                    session_id=session_id,
                    repo_url=repo_url,
                    questions=questions,
                    turns=turns,
                    transcript=final_transcript,
                    previous_errors=previous_errors,
                )
                assessment = _validate_llm_report_payload(
                    raw,
                    allowed_refs=allowed_refs,
                    allowed_intervals=allowed_intervals,
                    ref_to_code=ref_to_code,
                )
                break
            except Exception as exc:
                previous_errors = [f"Attempt {attempt} failed: {exc}"]

        if assessment is None:
            warnings.append(
                "LLM report generation failed validation after 1 retry; using conservative deterministic rubric fallback."
            )

    if assessment is None:
        assessment = _build_deterministic_assessment(repo_url, questions, turns)

    return VivaReport(
        session_id=session_id,
        repo_url=repo_url,
        generated_at=datetime.now(timezone.utc),
        overall_summary=assessment.overall_summary,
        rubric=assessment.rubric,
        transcript=final_transcript,
        limitations=_merge_limitations(warnings),
        human_review_note=_HUMAN_REVIEW_NOTE,
    )


class VivaReportBuilder:
    """ReportBuilder implementation compatible with VivaSessionEngine."""

    def __init__(self, *, llm_client: ReportLLM | None = None) -> None:
        self._llm_client = llm_client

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
        return build_viva_report(
            session_id=session_id,
            repo_url=repo_url,
            questions=questions,
            turns=turns,
            transcript=transcript,
            analysis_warnings=analysis_warnings,
            llm_client=self._llm_client,
        )
