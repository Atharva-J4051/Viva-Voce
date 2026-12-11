"""Comprehensive unit tests for server-side CodeEvidence grounding validation."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services.viva.evidence_validator import (
    EvidenceValidationError,
    ensure_valid_code_evidence,
    validate_code_evidence,
)
from app.services.viva.models import (
    CodeEvidence,
    CodeHotspot,
    CognitiveTier,
    RepoAnalysisOutput,
    SymbolType,
)

REPO_URL = "https://github.com/example-team/sample-app"

HS1_SNIPPET = (
    "def verify_token(token: str) -> dict:\n"
    "    if not token:\n"
    "        raise ValueError('Missing token')\n"
    "    return {'sub': token}"
)

HS2_SNIPPET = (
    "def process_order(order: dict) -> bool:\n"
    "    if 'id' not in order:\n"
    "        return False\n"
    "    return True"
)


def _make_analysis(hotspots: list[CodeHotspot] | None = None) -> RepoAnalysisOutput:
    default_hotspots = [
        CodeHotspot(
            hotspot_id="hs_1",
            file_path="app/auth.py",
            language="python",
            symbol_name="verify_token",
            symbol_type=SymbolType.FUNCTION,
            signature="def verify_token(token: str) -> dict:",
            start_line=14,
            end_line=17,
            snippet=HS1_SNIPPET,
            line_count=45,
            hotspot_score=0.92,
            hotspot_reasons=["validates empty token input"],
            suggested_tiers=[CognitiveTier.CODE_WALKTHROUGH, CognitiveTier.EDGE_CASE],
        ),
        CodeHotspot(
            hotspot_id="hs_2",
            file_path="app/service.py",
            language="python",
            symbol_name="process_order",
            symbol_type=SymbolType.FUNCTION,
            signature="def process_order(order: dict) -> bool:",
            start_line=10,
            end_line=13,
            snippet=HS2_SNIPPET,
            line_count=30,
            hotspot_score=0.85,
            hotspot_reasons=["branches on missing order id"],
            suggested_tiers=[CognitiveTier.DESIGN_RATIONALE],
        ),
    ]
    return RepoAnalysisOutput(
        repo_url=REPO_URL,
        default_branch="main",
        supported_languages=["python"],
        hotspots=default_hotspots if hotspots is None else hotspots,
    )


def _make_evidence(**overrides: object) -> CodeEvidence:
    data: dict[str, object] = {
        "hotspot_id": "hs_1",
        "file_path": "app/auth.py",
        "symbol_name": "verify_token",
        "start_line": 14,
        "end_line": 17,
        "snippet": HS1_SNIPPET,
    }
    data.update(overrides)
    return CodeEvidence(**data)  # type: ignore[arg-type]


def test_valid_full_and_subrange_evidence_accepted() -> None:
    analysis = _make_analysis()
    full = _make_evidence()

    result = validate_code_evidence(full, analysis, expected_repo_url=REPO_URL)
    assert result.is_valid is True
    assert result.errors == []
    assert result.evidence == full
    assert result.hotspot is not None
    assert result.hotspot.hotspot_id == "hs_1"

    # Narrower validated sub-range (lines 15-16 inside 14-17)
    subrange = _make_evidence(
        start_line=15,
        end_line=16,
        snippet="if not token:\n        raise ValueError('Missing token')",
    )
    validated = ensure_valid_code_evidence(subrange, analysis, expected_repo_url=REPO_URL)
    assert validated == subrange


def test_multiple_hotspots_targeted_and_cross_hotspot_mixing_rejected() -> None:
    analysis = _make_analysis()

    hs2_evidence = CodeEvidence(
        hotspot_id="hs_2",
        file_path="app/service.py",
        symbol_name="process_order",
        start_line=10,
        end_line=13,
        snippet=HS2_SNIPPET,
    )
    res = validate_code_evidence(hs2_evidence, analysis)
    assert res.is_valid is True
    assert res.hotspot is not None and res.hotspot.hotspot_id == "hs_2"

    # Mixing hs_1 ID with hs_2 file/symbol/snippet fails
    mixed = CodeEvidence(
        hotspot_id="hs_1",
        file_path="app/service.py",
        symbol_name="process_order",
        start_line=10,
        end_line=13,
        snippet=HS2_SNIPPET,
    )
    bad = validate_code_evidence(mixed, analysis)
    assert bad.is_valid is False
    assert any("file_path mismatch" in err for err in bad.errors)
    assert any("symbol_name mismatch" in err for err in bad.errors)


def test_unknown_hotspot_id_rejected() -> None:
    analysis = _make_analysis()
    unknown = _make_evidence(hotspot_id="hs_999")

    result = validate_code_evidence(unknown, analysis)
    assert result.is_valid is False
    assert result.evidence is None
    assert any("Unknown hotspot_id" in err for err in result.errors)

    with pytest.raises(EvidenceValidationError):
        ensure_valid_code_evidence(unknown, analysis)


def test_incorrect_file_path_rejected() -> None:
    analysis = _make_analysis()
    wrong_path = _make_evidence(file_path="app/other.py")

    result = validate_code_evidence(wrong_path, analysis)
    assert result.is_valid is False
    assert any("file_path mismatch" in err for err in result.errors)


def test_incorrect_symbol_name_rejected() -> None:
    analysis = _make_analysis()
    wrong_symbol = _make_evidence(symbol_name="invented_helper")

    result = validate_code_evidence(wrong_symbol, analysis)
    assert result.is_valid is False
    assert any("symbol_name mismatch" in err for err in result.errors)


@pytest.mark.parametrize(
    ("start_line", "end_line"),
    [
        (13, 17),  # starts before hotspot
        (14, 18),  # ends after hotspot
        (1, 5),    # completely outside hotspot
    ],
)
def test_line_ranges_outside_hotspot_rejected(start_line: int, end_line: int) -> None:
    analysis = _make_analysis()
    outside = _make_evidence(start_line=start_line, end_line=end_line)

    result = validate_code_evidence(outside, analysis)
    assert result.is_valid is False
    assert any("outside hotspot" in err for err in result.errors)


def test_invented_or_mismatched_snippet_rejected() -> None:
    analysis = _make_analysis()

    invented = _make_evidence(
        snippet=(
            "def verify_token(token: str) -> dict:\n"
            "    if token == 'admin':\n"
            "        return {'admin': True}\n"
            "    return {}"
        )
    )
    res_invented = validate_code_evidence(invented, analysis)
    assert res_invented.is_valid is False
    assert any("not grounded" in err for err in res_invented.errors)

    # Valid line numbers (15-16), but snippet taken from lines 16-17
    wrong_slice = _make_evidence(
        start_line=15,
        end_line=16,
        snippet="raise ValueError('Missing token')\n    return {'sub': token}",
    )
    res_slice = validate_code_evidence(wrong_slice, analysis)
    assert res_slice.is_valid is False
    assert any("not grounded" in err for err in res_slice.errors)


@pytest.mark.parametrize(
    "unsafe_path",
    [
        "/etc/passwd",
        "../secret.py",
        "app/../../secret.py",
        "C:/repo/auth.py",
        "app/auth.py\x00.py",
    ],
)
def test_unsafe_paths_in_raw_evidence_rejected(unsafe_path: str) -> None:
    analysis = _make_analysis()
    raw_evidence = {
        "hotspot_id": "hs_1",
        "file_path": unsafe_path,
        "symbol_name": "verify_token",
        "start_line": 14,
        "end_line": 17,
        "snippet": HS1_SNIPPET,
    }

    result = validate_code_evidence(raw_evidence, analysis)
    assert result.is_valid is False
    assert result.errors


@pytest.mark.parametrize(
    "malformed",
    [
        None,
        {},
        "not-a-dict",
        {
            "hotspot_id": "hs_1",
            "file_path": "app/auth.py",
            "symbol_name": "verify_token",
            "start_line": 17,
            "end_line": 14,  # inverted range
            "snippet": HS1_SNIPPET,
        },
        {
            "hotspot_id": "hs_1",
            "file_path": "app/auth.py",
            "symbol_name": "verify_token",
            "start_line": 14,
            "end_line": 17,
            "snippet": "   ",  # empty snippet
        },
        {
            "hotspot_id": "hs_1",
            "file_path": "app/auth.py",
            "symbol_name": "verify_token",
            "start_line": 14,
            "end_line": 17,
            "snippet": HS1_SNIPPET,
            "unexpected_field": "extra",
        },
    ],
)
def test_empty_or_malformed_evidence_rejected(malformed: object) -> None:
    analysis = _make_analysis()

    result = validate_code_evidence(malformed, analysis)
    assert result.is_valid is False
    assert result.errors

    with pytest.raises(EvidenceValidationError):
        ensure_valid_code_evidence(malformed, analysis)


def test_different_repository_analysis_rejected() -> None:
    other_repo_analysis = RepoAnalysisOutput(
        repo_url="https://github.com/other-org/other-repo",
        supported_languages=["python"],
        hotspots=_make_analysis().hotspots,
    )
    evidence = _make_evidence()

    result = validate_code_evidence(
        evidence,
        other_repo_analysis,
        expected_repo_url=REPO_URL,
    )
    assert result.is_valid is False
    assert any("Repository analysis mismatch" in err for err in result.errors)


def test_model_construct_bypassed_evidence_still_rejected() -> None:
    analysis = _make_analysis()
    unvalidated = CodeEvidence.model_construct(
        hotspot_id="hs_1",
        file_path="../app/auth.py",
        symbol_name="verify_token",
        start_line=14,
        end_line=17,
        snippet=HS1_SNIPPET,
    )

    result = validate_code_evidence(unvalidated, analysis)
    assert result.is_valid is False
    assert result.errors
