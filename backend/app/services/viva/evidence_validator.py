"""Server-side validator ensuring question CodeEvidence is strictly grounded in RepoAnalysisOutput."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import Field, ValidationError

from app.services.viva.models import (
    CodeEvidence,
    CodeHotspot,
    RepoAnalysisOutput,
    StrictModel,
)


class EvidenceValidationError(ValueError):
    """Raised when question code evidence fails server-side grounding checks."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = tuple(errors)
        super().__init__("; ".join(errors))


class EvidenceValidationResult(StrictModel):
    """Structured result returned by server-side evidence validation."""

    is_valid: bool
    evidence: CodeEvidence | None = None
    hotspot: CodeHotspot | None = None
    errors: list[str] = Field(default_factory=list)


def _normalize_lines(text: str) -> list[str]:
    return [line.strip() for line in text.replace("\r\n", "\n").split("\n")]


def _is_contiguous_subsequence(needle: list[str], haystack: list[str]) -> bool:
    if not needle or len(needle) > len(haystack):
        return False
    window = len(needle)
    return any(haystack[i : i + window] == needle for i in range(len(haystack) - window + 1))


def _is_snippet_grounded(evidence: CodeEvidence, hotspot: CodeHotspot) -> bool:
    hotspot_lines = _normalize_lines(hotspot.snippet)
    evidence_lines = _normalize_lines(evidence.snippet)
    if not any(evidence_lines):
        return False

    expected_hotspot_span = hotspot.end_line - hotspot.start_line + 1
    if len(hotspot_lines) == expected_hotspot_span:
        offset_start = evidence.start_line - hotspot.start_line
        offset_end = evidence.end_line - hotspot.start_line + 1
        expected_slice = hotspot_lines[offset_start:offset_end]
        return evidence_lines == expected_slice

    return _is_contiguous_subsequence(evidence_lines, hotspot_lines)


def _coerce_evidence(evidence: CodeEvidence | Mapping[str, Any] | Any) -> tuple[CodeEvidence | None, list[str]]:
    if evidence is None:
        return None, ["CodeEvidence must not be None."]

    try:
        payload = evidence.model_dump() if isinstance(evidence, CodeEvidence) else evidence
        validated = CodeEvidence.model_validate(payload)
        return validated, []
    except ValidationError as exc:
        messages = [
            f"{'.'.join(str(part) for part in err['loc']) or 'evidence'}: {err['msg']}"
            for err in exc.errors()
        ]
        return None, messages


def validate_code_evidence(
    evidence: CodeEvidence | Mapping[str, Any] | Any,
    analysis: RepoAnalysisOutput,
    *,
    expected_repo_url: str | None = None,
) -> EvidenceValidationResult:
    """Validate that CodeEvidence strictly matches a hotspot in RepoAnalysisOutput."""
    errors: list[str] = []

    if not isinstance(analysis, RepoAnalysisOutput):
        return EvidenceValidationResult(
            is_valid=False,
            errors=["analysis must be a valid RepoAnalysisOutput instance."],
        )

    if expected_repo_url is not None:
        try:
            normalized_expected_url = RepoAnalysisOutput(repo_url=expected_repo_url).repo_url
        except ValidationError as exc:
            return EvidenceValidationResult(
                is_valid=False,
                errors=[f"Invalid expected_repo_url: {exc.errors()[0]['msg']}"],
            )
        if normalized_expected_url != analysis.repo_url:
            errors.append(
                f"Repository analysis mismatch: expected {normalized_expected_url!r}, "
                f"got {analysis.repo_url!r}."
            )

    validated_evidence, coercion_errors = _coerce_evidence(evidence)
    if validated_evidence is None:
        errors.extend(coercion_errors)
        return EvidenceValidationResult(is_valid=False, errors=errors)

    matching_hotspots = [
        hs for hs in analysis.hotspots if hs.hotspot_id == validated_evidence.hotspot_id
    ]
    if not matching_hotspots:
        errors.append(
            f"Unknown hotspot_id {validated_evidence.hotspot_id!r}: not present in repository analysis."
        )
        return EvidenceValidationResult(is_valid=False, errors=errors)

    if len(matching_hotspots) > 1:
        errors.append(
            f"Ambiguous hotspot_id {validated_evidence.hotspot_id!r}: multiple matching hotspots in analysis."
        )
        return EvidenceValidationResult(is_valid=False, errors=errors)

    hotspot = matching_hotspots[0]

    if validated_evidence.file_path != hotspot.file_path:
        errors.append(
            f"file_path mismatch for hotspot {hotspot.hotspot_id!r}: "
            f"expected {hotspot.file_path!r}, got {validated_evidence.file_path!r}."
        )

    if validated_evidence.symbol_name != hotspot.symbol_name:
        errors.append(
            f"symbol_name mismatch for hotspot {hotspot.hotspot_id!r}: "
            f"expected {hotspot.symbol_name!r}, got {validated_evidence.symbol_name!r}."
        )

    if (
        validated_evidence.start_line < hotspot.start_line
        or validated_evidence.end_line > hotspot.end_line
    ):
        errors.append(
            f"Line range {validated_evidence.start_line}-{validated_evidence.end_line} falls outside "
            f"hotspot {hotspot.hotspot_id!r} range {hotspot.start_line}-{hotspot.end_line}."
        )

    if not errors and not _is_snippet_grounded(validated_evidence, hotspot):
        errors.append(
            f"Evidence snippet is not grounded in hotspot {hotspot.hotspot_id!r} snippet."
        )

    if errors:
        return EvidenceValidationResult(is_valid=False, errors=errors)

    return EvidenceValidationResult(
        is_valid=True,
        evidence=validated_evidence,
        hotspot=hotspot,
        errors=[],
    )


def ensure_valid_code_evidence(
    evidence: CodeEvidence | Mapping[str, Any] | Any,
    analysis: RepoAnalysisOutput,
    *,
    expected_repo_url: str | None = None,
) -> CodeEvidence:
    """Validate CodeEvidence and return it, raising EvidenceValidationError on failure."""
    result = validate_code_evidence(
        evidence,
        analysis,
        expected_repo_url=expected_repo_url,
    )
    if not result.is_valid or result.evidence is None:
        raise EvidenceValidationError(result.errors)
    return result.evidence
