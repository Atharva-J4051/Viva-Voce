"""Deterministic 10-point answer scorer, traffic-light classifier, and evaluation pipeline (Section 6)."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.services.analyzer.fact_extractor import FunctionFactProfile
from app.services.exam.claim_matcher import (
    ClaimVerdict,
    EvaluatedClaim,
    ExtractedClaim,
    extract_claims_deterministic,
    match_claims,
)
from app.services.exam.models import (
    AnswerJobStatus,
    ClaimRecord,
    KeyPointRecord,
    ScoreBreakdown,
    ScoreRecord,
    TrafficLight,
)


class _StrictPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class LLMClaimItem(_StrictPayload):
    quote: str = Field(..., min_length=1)
    predicate: str = Field(..., min_length=1)
    target: str = ""
    polarity: str = "positive"


class LLMClaimExtractionPayload(_StrictPayload):
    claims: list[LLMClaimItem] = Field(default_factory=list)


class LLMCoveredPoint(_StrictPayload):
    fact_id: str = Field(..., min_length=1)
    quote: str = Field(..., min_length=1)


class LLMCoveragePayload(_StrictPayload):
    covered_points: list[LLMCoveredPoint] = Field(default_factory=list)
    depth_quotes: list[str] = Field(default_factory=list)


class ExamEvaluationLLM(Protocol):
    """Provider-agnostic interface for claim extraction and transcript-quoted coverage."""

    def extract_claims(
        self,
        *,
        function_name: str,
        transcript: str,
        allowed_predicates: list[str],
        previous_errors: list[str] | None = None,
    ) -> str | Mapping[str, Any]:
        """Split student transcript into claims using Section 11 claim extraction prompt."""

    def evaluate_coverage(
        self,
        *,
        function_name: str,
        transcript: str,
        key_points: list[KeyPointRecord],
        previous_errors: list[str] | None = None,
    ) -> str | Mapping[str, Any]:
        """Return covered key points and trade-off/edge-case explanations with exact transcript quotes."""


@dataclass(frozen=True, slots=True)
class EvaluationPipelineOutcome:
    """Complete verified evaluation output for one student answer."""

    status: AnswerJobStatus
    claims: list[ClaimRecord]
    score: ScoreRecord
    suggested_followup: str | None = None


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def quote_exists_in_transcript(quote: str, transcript: str) -> bool:
    """Reject any AI-supplied quote that is not genuinely present in the student's transcript."""
    q_norm = _normalize_ws(quote)
    t_norm = _normalize_ws(transcript)
    if not q_norm or not t_norm:
        return False
    return q_norm in t_norm


def compute_answer_score(
    *,
    answer_id: str,
    evaluated_claims: Sequence[EvaluatedClaim],
    key_points: Sequence[KeyPointRecord],
    covered_key_point_ids: Sequence[str],
    depth_quotes: Sequence[str],
    transcript: str,
    hints_used: int = 0,
    stt_quality: str = "clear",
    is_python_repo: bool = True,
    llm_validation_failed: bool = False,
) -> ScoreRecord:
    """Compute the 0..10 score and traffic light strictly in Python code (Section 6.4 & 6.5)."""
    supported_claims = [c for c in evaluated_claims if c.verdict == ClaimVerdict.SUPPORTED]
    contradicted_claims = [c for c in evaluated_claims if c.verdict == ClaimVerdict.CONTRADICTED]

    supported_count = len(supported_claims)
    contradicted_count = len(contradicted_claims)
    checkable_count = supported_count + contradicted_count

    # 1. Correctness (4 points)
    if checkable_count > 0:
        correctness = 4.0 * supported_count / checkable_count
    else:
        correctness = 0.0

    # 2. Completeness (2 points)
    valid_kp_ids = [kp.fact_id for kp in key_points]
    covered_set = {fid for fid in covered_key_point_ids if fid in valid_kp_ids}
    if valid_kp_ids:
        completeness = 2.0 * len(covered_set) / len(valid_kp_ids)
    else:
        completeness = 0.0

    # 3. Consistency with code (2 points)
    key_point_fact_set = set(valid_kp_ids)
    contradicted_fact_ids = {
        fid for c in contradicted_claims for fid in c.fact_ids
    }
    touches_key_point = bool(contradicted_fact_ids & key_point_fact_set)
    if contradicted_count == 0:
        consistency = 2.0
    elif contradicted_count == 1 and not touches_key_point:
        consistency = 1.0
    else:
        consistency = 0.0

    # 4. Depth (2 points): only accept quotes genuinely present in the transcript
    verified_depth = []
    seen_depth: set[str] = set()
    for dq in depth_quotes:
        norm_dq = _normalize_ws(dq)
        if norm_dq and norm_dq not in seen_depth and quote_exists_in_transcript(dq, transcript):
            seen_depth.add(norm_dq)
            verified_depth.append(dq.strip())
    depth = min(2.0, float(len(verified_depth)))

    # Hint deduction: -0.5 per accepted hint
    safe_hints = max(0, hints_used)
    hint_deduction = 0.5 * safe_hints

    raw_total = correctness + completeness + consistency + depth - hint_deduction
    rounded_total = max(0.0, round(raw_total * 2.0) / 2.0)

    parts = ScoreBreakdown(
        correctness=round(correctness, 4),
        completeness=round(completeness, 4),
        consistency=round(consistency, 4),
        depth=round(depth, 4),
    )

    covered_descriptions = [kp.description for kp in key_points if kp.fact_id in covered_set]
    missed_descriptions = [kp.description for kp in key_points if kp.fact_id not in covered_set]

    # Section 6.5 Traffic light & Needs human review check in exact priority order
    word_count = len(re.findall(r"\S+", transcript))
    review_reasons: list[str] = []
    if not is_python_repo:
        review_reasons.append("Fact-checking is only available for Python repositories.")
    if llm_validation_failed:
        review_reasons.append("Automated evaluation output failed schema validation twice.")
    if stt_quality == "unclear":
        review_reasons.append("Audio transcription quality was unclear.")
    if word_count < 15:
        review_reasons.append("Answer is under 15 words.")
    if is_python_repo and checkable_count < 2:
        review_reasons.append("Fewer than 2 checkable code claims were found.")

    if review_reasons:
        return ScoreRecord(
            answer_id=answer_id,
            parts=parts,
            hint_deduction=hint_deduction,
            ai_total=None,
            light=TrafficLight.GREY,
            needs_review_reason=" ".join(review_reasons),
            covered_key_points=covered_descriptions,
            missed_key_points=missed_descriptions,
            depth_quotes=verified_depth,
        )

    if rounded_total < 4.0:
        light = TrafficLight.RED
    elif rounded_total >= 7.0 and contradicted_count == 0:
        light = TrafficLight.GREEN
    else:
        light = TrafficLight.AMBER

    return ScoreRecord(
        answer_id=answer_id,
        parts=parts,
        hint_deduction=hint_deduction,
        ai_total=rounded_total,
        light=light,
        needs_review_reason=None,
        covered_key_points=covered_descriptions,
        missed_key_points=missed_descriptions,
        depth_quotes=verified_depth,
    )


def _fallback_coverage_from_claims(
    *,
    transcript: str,
    evaluated_claims: Sequence[EvaluatedClaim],
    key_points: Sequence[KeyPointRecord],
) -> tuple[list[str], list[str]]:
    """Deterministic fallback coverage when no LLM is configured (no fake scores)."""
    supported_fact_ids = {
        fid
        for c in evaluated_claims
        if c.verdict == ClaimVerdict.SUPPORTED
        for fid in c.fact_ids
    }
    covered_ids = [kp.fact_id for kp in key_points if kp.fact_id in supported_fact_ids]

    depth_quotes: list[str] = []
    lower = transcript.lower()
    for sentence in re.split(r"[.!?\n]+", transcript):
        cleaned = sentence.strip()
        if not cleaned:
            continue
        if any(
            marker in cleaned.lower()
            for marker in ("edge case", "trade-off", "tradeoff", "empty", "invalid", "boundary", "timeout", "if not")
        ):
            depth_quotes.append(cleaned)
            if len(depth_quotes) >= 2:
                break
    return covered_ids, depth_quotes


def _suggest_followup_for_contradiction(
    evaluated_claims: Sequence[EvaluatedClaim],
    function_name: str,
) -> str | None:
    contradicted = next((c for c in evaluated_claims if c.verdict == ClaimVerdict.CONTRADICTED), None)
    if contradicted is None:
        return None
    return (
        f"Looking closely at `{function_name}`, you mentioned \"{contradicted.quote}\" — "
        f"can you re-check what the code actually does at lines {', '.join(map(str, contradicted.lines)) or 'shown'}?"
    )


def evaluate_exam_answer(
    *,
    answer_id: str,
    transcript: str,
    profile: FunctionFactProfile | None,
    function_name: str,
    key_points: Sequence[KeyPointRecord],
    hints_used: int = 0,
    stt_quality: str = "clear",
    is_python_repo: bool = True,
    llm_client: ExamEvaluationLLM | None = None,
) -> EvaluationPipelineOutcome:
    """Run claim extraction, AST matching, verified coverage, and code-computed scoring."""
    allowed_predicates = [
        "call",
        "async",
        "raise",
        "except",
        "early_return",
        "check",
        "signature",
        "other",
    ]
    llm_failed = False
    extracted_claims: list[ExtractedClaim] = []

    if not is_python_repo:
        # Section 3.2: non-Python repos cannot be AST fact-checked -> mark Needs human review
        score = compute_answer_score(
            answer_id=answer_id,
            evaluated_claims=[],
            key_points=key_points,
            covered_key_point_ids=[],
            depth_quotes=[],
            transcript=transcript,
            hints_used=hints_used,
            stt_quality=stt_quality,
            is_python_repo=False,
            llm_validation_failed=False,
        )
        return EvaluationPipelineOutcome(
            status=AnswerJobStatus.NEEDS_REVIEW,
            claims=[],
            score=score,
        )

    if llm_client is not None:
        prev_errs: list[str] | None = None
        claim_payload: LLMClaimExtractionPayload | None = None
        for attempt in range(1, 3):
            try:
                raw = llm_client.extract_claims(
                    function_name=function_name,
                    transcript=transcript,
                    allowed_predicates=allowed_predicates,
                    previous_errors=prev_errs,
                )
                parsed = json.loads(raw) if isinstance(raw, str) else dict(raw)
                claim_payload = LLMClaimExtractionPayload.model_validate(parsed)
                break
            except Exception as exc:
                prev_errs = [f"Attempt {attempt} failed: {exc}"]

        if claim_payload is None:
            llm_failed = True
        else:
            extracted_claims = [
                ExtractedClaim(
                    quote=item.quote,
                    predicate=item.predicate,
                    target=item.target,
                    polarity=item.polarity,
                )
                for item in claim_payload.claims
            ]
    else:
        extracted_claims = extract_claims_deterministic(transcript, profile)

    evaluated_claims = match_claims(extracted_claims, profile)

    covered_ids: list[str] = []
    depth_quotes: list[str] = []

    if llm_client is not None and not llm_failed:
        prev_cov_errs: list[str] | None = None
        cov_payload: LLMCoveragePayload | None = None
        for attempt in range(1, 3):
            try:
                raw_cov = llm_client.evaluate_coverage(
                    function_name=function_name,
                    transcript=transcript,
                    key_points=list(key_points),
                    previous_errors=prev_cov_errs,
                )
                parsed_cov = json.loads(raw_cov) if isinstance(raw_cov, str) else dict(raw_cov)
                candidate = LLMCoveragePayload.model_validate(parsed_cov)
                # Reject any quote not found in transcript (Section 6.3 step 3)
                bad_quotes = [
                    p.quote
                    for p in candidate.covered_points
                    if not quote_exists_in_transcript(p.quote, transcript)
                ] + [
                    dq
                    for dq in candidate.depth_quotes
                    if not quote_exists_in_transcript(dq, transcript)
                ]
                if bad_quotes:
                    raise ValueError(f"Quoted text not found in transcript: {bad_quotes}")
                cov_payload = candidate
                break
            except Exception as exc:
                prev_cov_errs = [f"Attempt {attempt} failed: {exc}"]

        if cov_payload is None:
            llm_failed = True
        else:
            covered_ids = [p.fact_id for p in cov_payload.covered_points]
            depth_quotes = list(cov_payload.depth_quotes)
    elif not llm_failed:
        covered_ids, depth_quotes = _fallback_coverage_from_claims(
            transcript=transcript,
            evaluated_claims=evaluated_claims,
            key_points=key_points,
        )

    score = compute_answer_score(
        answer_id=answer_id,
        evaluated_claims=evaluated_claims,
        key_points=key_points,
        covered_key_point_ids=covered_ids,
        depth_quotes=depth_quotes,
        transcript=transcript,
        hints_used=hints_used,
        stt_quality=stt_quality,
        is_python_repo=is_python_repo,
        llm_validation_failed=llm_failed,
    )

    claim_records = [
        ClaimRecord(
            claim_id=c.claim_id,
            answer_id=answer_id,
            quote=c.quote,
            predicate=c.predicate,
            target=c.target,
            polarity=c.polarity,
            verdict=c.verdict.value,
            fact_ids=c.fact_ids,
            lines=c.lines,
            explanation=c.explanation,
        )
        for c in evaluated_claims
    ]

    final_status = (
        AnswerJobStatus.NEEDS_REVIEW
        if score.light == TrafficLight.GREY
        else AnswerJobStatus.SCORED
    )
    suggested_fu = _suggest_followup_for_contradiction(evaluated_claims, function_name)
    return EvaluationPipelineOutcome(
        status=final_status,
        claims=claim_records,
        score=score,
        suggested_followup=suggested_fu,
    )
