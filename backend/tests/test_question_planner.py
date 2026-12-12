"""Comprehensive unit tests for the grounded VivaVoce question planner."""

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
    CodeHotspot,
    CognitiveTier,
    RepoAnalysisOutput,
    SymbolType,
)
from app.services.viva.question_planner import plan_viva_questions

REPO_URL = "https://github.com/example-team/sample-app"


def _make_hotspots(count: int = 4) -> list[CodeHotspot]:
    specs = [
        (
            "hs_1",
            "app/auth.py",
            "verify_token",
            14,
            17,
            "def verify_token(token: str) -> dict:\n    if not token:\n        raise ValueError('Missing token')\n    return {'sub': token}",
            0.95,
            ["validates empty token and raises ValueError"],
            [CognitiveTier.CODE_WALKTHROUGH],
            ["ValueError"],
        ),
        (
            "hs_2",
            "app/service.py",
            "process_order",
            10,
            13,
            "def process_order(order: dict) -> bool:\n    if 'id' not in order:\n        return False\n    return save_order(order)",
            0.90,
            ["delegates persistence after checking order id"],
            [CognitiveTier.DESIGN_RATIONALE],
            ["save_order"],
        ),
        (
            "hs_3",
            "app/validator.py",
            "parse_limit",
            5,
            8,
            "def parse_limit(raw: str) -> int:\n    value = int(raw)\n    if value < 1 or value > 100:\n        raise ValueError('Out of range')\n    return value",
            0.85,
            ["enforces lower and upper bounds"],
            [CognitiveTier.EDGE_CASE],
            ["int", "ValueError"],
        ),
        (
            "hs_4",
            "app/formatter.py",
            "format_summary",
            20,
            23,
            "def format_summary(items: list[str]) -> str:\n    cleaned = [item.strip() for item in items if item.strip()]\n    return ', '.join(cleaned)",
            0.80,
            ["filters blank items before joining"],
            [CognitiveTier.MODIFICATION_CHALLENGE],
            [],
        ),
    ]
    return [
        CodeHotspot(
            hotspot_id=hs_id,
            file_path=file_path,
            language="python",
            symbol_name=symbol,
            symbol_type=SymbolType.FUNCTION,
            signature=f"def {symbol}(...):",
            start_line=start,
            end_line=end,
            snippet=snippet,
            line_count=50,
            hotspot_score=score,
            hotspot_reasons=reasons,
            suggested_tiers=tiers,
            dependencies=deps,
        )
        for hs_id, file_path, symbol, start, end, snippet, score, reasons, tiers, deps in specs[:count]
    ]


def _make_analysis(count: int = 4) -> RepoAnalysisOutput:
    return RepoAnalysisOutput(
        repo_url=REPO_URL,
        default_branch="main",
        supported_languages=["python"],
        unsupported_files_count=2,
        warnings=["Only Python files were analyzed."],
        hotspots=_make_hotspots(count),
    )


def _llm_item_from_hotspot(
    hotspot: CodeHotspot,
    tier: CognitiveTier,
    prompt: str | None = None,
) -> dict[str, Any]:
    return {
        "cognitive_tier": tier.value,
        "prompt": prompt or f"Explain {hotspot.symbol_name} in {hotspot.file_path} ({tier.value}).",
        "evidence": {
            "hotspot_id": hotspot.hotspot_id,
            "file_path": hotspot.file_path,
            "symbol_name": hotspot.symbol_name,
            "start_line": hotspot.start_line,
            "end_line": hotspot.end_line,
            "snippet": hotspot.snippet,
        },
        "expected_concepts": [f"explains {hotspot.symbol_name}"],
    }


class StubQuestionLLM:
    """Controllable fake LLM returning scripted responses per call."""

    def __init__(self, responses: list[Any]) -> None:
        self.responses = list(responses)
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
                "allowed_tiers": allowed_tiers,
                "previous_errors": previous_errors,
            }
        )
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def test_generates_four_grounded_questions_covering_all_tiers_with_llm() -> None:
    analysis = _make_analysis(4)
    hs = analysis.hotspots
    valid_payload = json.dumps(
        {
            "questions": [
                _llm_item_from_hotspot(hs[0], CognitiveTier.CODE_WALKTHROUGH),
                _llm_item_from_hotspot(hs[1], CognitiveTier.DESIGN_RATIONALE),
                _llm_item_from_hotspot(hs[2], CognitiveTier.EDGE_CASE),
                _llm_item_from_hotspot(hs[3], CognitiveTier.MODIFICATION_CHALLENGE),
            ]
        }
    )
    llm = StubQuestionLLM([valid_payload])

    result = plan_viva_questions(analysis, llm_client=llm)

    assert result.sufficient_evidence is True
    assert result.used_fallback is False
    assert result.llm_attempts == 1
    assert len(result.questions) == 4
    assert [q.question_id for q in result.questions] == ["q_1", "q_2", "q_3", "q_4"]
    assert [q.order for q in result.questions] == [1, 2, 3, 4]
    assert {q.cognitive_tier for q in result.questions} == {
        CognitiveTier.CODE_WALKTHROUGH,
        CognitiveTier.DESIGN_RATIONALE,
        CognitiveTier.EDGE_CASE,
        CognitiveTier.MODIFICATION_CHALLENGE,
    }
    for q in result.questions:
        assert validate_code_evidence(q.evidence, analysis, expected_repo_url=REPO_URL).is_valid is True


def test_deterministic_mode_without_llm_covers_all_tiers_and_validates_evidence() -> None:
    analysis = _make_analysis(4)

    result = plan_viva_questions(analysis, llm_client=None)

    assert result.sufficient_evidence is True
    assert result.used_fallback is True
    assert result.llm_attempts == 0
    assert len(result.questions) == 4
    assert [q.question_id for q in result.questions] == ["q_1", "q_2", "q_3", "q_4"]
    assert {q.cognitive_tier for q in result.questions} == set(CognitiveTier)
    for q in result.questions:
        assert validate_code_evidence(q.evidence, analysis, expected_repo_url=REPO_URL).is_valid is True
        assert "you wrote" not in q.prompt.lower()
        assert q.expected_concepts


def test_three_hotspots_generates_three_sequential_questions() -> None:
    analysis = _make_analysis(3)

    result = plan_viva_questions(analysis, llm_client=None)

    assert result.sufficient_evidence is True
    assert len(result.questions) == 3
    assert [q.question_id for q in result.questions] == ["q_1", "q_2", "q_3"]
    assert [q.order for q in result.questions] == [1, 2, 3]
    assert len({q.cognitive_tier for q in result.questions}) == 3


@pytest.mark.parametrize("hotspot_count", [0, 1, 2])
def test_insufficient_evidence_disclosed_without_calling_llm(hotspot_count: int) -> None:
    analysis = _make_analysis(hotspot_count)
    llm = StubQuestionLLM([])

    result = plan_viva_questions(analysis, llm_client=llm)

    assert result.sufficient_evidence is False
    assert result.questions == []
    assert result.llm_attempts == 0
    assert llm.calls == []
    assert result.insufficient_evidence_reason is not None
    assert "Insufficient code evidence" in result.insufficient_evidence_reason


def test_unknown_hotspot_id_rejected_and_retried() -> None:
    analysis = _make_analysis(3)
    hs = analysis.hotspots

    bad_item = _llm_item_from_hotspot(hs[0], CognitiveTier.CODE_WALKTHROUGH)
    bad_item["evidence"]["hotspot_id"] = "hs_unknown"

    attempt1 = {"questions": [bad_item, _llm_item_from_hotspot(hs[1], CognitiveTier.DESIGN_RATIONALE), _llm_item_from_hotspot(hs[2], CognitiveTier.EDGE_CASE)]}
    attempt2 = {
        "questions": [
            _llm_item_from_hotspot(hs[0], CognitiveTier.CODE_WALKTHROUGH),
            _llm_item_from_hotspot(hs[1], CognitiveTier.DESIGN_RATIONALE),
            _llm_item_from_hotspot(hs[2], CognitiveTier.EDGE_CASE),
        ]
    }
    llm = StubQuestionLLM([attempt1, attempt2])

    result = plan_viva_questions(analysis, llm_client=llm)

    assert result.sufficient_evidence is True
    assert result.used_fallback is False
    assert result.llm_attempts == 2
    assert len(llm.calls) == 2
    assert llm.calls[1]["previous_errors"] is not None
    assert all(q.evidence.hotspot_id in {"hs_1", "hs_2", "hs_3"} for q in result.questions)


def test_invented_snippet_rejected_and_falls_back_after_retry_failure() -> None:
    analysis = _make_analysis(3)
    hs = analysis.hotspots

    invented = _llm_item_from_hotspot(hs[0], CognitiveTier.CODE_WALKTHROUGH)
    invented["evidence"]["snippet"] = "def fake_function():\n    return 'invented'"

    bad_payload = {
        "questions": [
            invented,
            _llm_item_from_hotspot(hs[1], CognitiveTier.DESIGN_RATIONALE),
            _llm_item_from_hotspot(hs[2], CognitiveTier.EDGE_CASE),
        ]
    }
    llm = StubQuestionLLM([bad_payload, bad_payload])

    result = plan_viva_questions(analysis, llm_client=llm)

    assert result.sufficient_evidence is True
    assert result.used_fallback is True
    assert result.llm_attempts == 2
    assert len(result.questions) == 3
    for q in result.questions:
        assert "fake_function" not in q.evidence.snippet
        assert validate_code_evidence(q.evidence, analysis).is_valid is True


def test_duplicate_or_repetitive_questions_handled() -> None:
    analysis = _make_analysis(3)
    hs = analysis.hotspots

    # 4 questions returned where 1 is duplicate prompt -> filtered to 3 valid unique questions
    dup_prompt = "Walk through verify_token."
    payload = {
        "questions": [
            _llm_item_from_hotspot(hs[0], CognitiveTier.CODE_WALKTHROUGH, prompt=dup_prompt),
            _llm_item_from_hotspot(hs[1], CognitiveTier.DESIGN_RATIONALE, prompt=f"  {dup_prompt} "),
            _llm_item_from_hotspot(hs[1], CognitiveTier.DESIGN_RATIONALE, prompt="Explain process_order structure."),
            _llm_item_from_hotspot(hs[2], CognitiveTier.EDGE_CASE, prompt="Explain parse_limit bounds."),
        ]
    }
    llm = StubQuestionLLM([payload])

    result = plan_viva_questions(analysis, llm_client=llm)

    assert result.sufficient_evidence is True
    assert result.used_fallback is False
    assert len(result.questions) == 3
    assert [q.question_id for q in result.questions] == ["q_1", "q_2", "q_3"]
    assert len({_q.prompt.lower() for _q in result.questions}) == 3


def test_repetitive_single_hotspot_only_triggers_retry_and_fallback() -> None:
    analysis = _make_analysis(3)
    hs0 = analysis.hotspots[0]

    # All 3 questions target only hs_1 across different tiers -> insufficient hotspot diversity
    only_hs1 = {
        "questions": [
            _llm_item_from_hotspot(hs0, CognitiveTier.CODE_WALKTHROUGH, prompt="Q1"),
            _llm_item_from_hotspot(hs0, CognitiveTier.DESIGN_RATIONALE, prompt="Q2"),
            _llm_item_from_hotspot(hs0, CognitiveTier.EDGE_CASE, prompt="Q3"),
        ]
    }
    llm = StubQuestionLLM([only_hs1, only_hs1])

    result = plan_viva_questions(analysis, llm_client=llm)

    assert result.used_fallback is True
    assert result.llm_attempts == 2
    assert len({q.evidence.hotspot_id for q in result.questions}) == 3


def test_malformed_llm_output_and_hidden_cot_retries_once_then_succeeds() -> None:
    analysis = _make_analysis(3)
    hs = analysis.hotspots

    malformed_json = "{not valid json"
    valid_retry = {
        "questions": [
            _llm_item_from_hotspot(hs[0], CognitiveTier.CODE_WALKTHROUGH),
            _llm_item_from_hotspot(hs[1], CognitiveTier.DESIGN_RATIONALE),
            _llm_item_from_hotspot(hs[2], CognitiveTier.EDGE_CASE),
        ]
    }
    llm = StubQuestionLLM([malformed_json, valid_retry])

    result = plan_viva_questions(analysis, llm_client=llm)

    assert result.sufficient_evidence is True
    assert result.used_fallback is False
    assert result.llm_attempts == 2
    assert len(llm.calls) == 2

    # Hidden chain-of-thought field in LLM response is rejected on attempt 1 and triggers retry
    with_hidden_cot = {
        "chain_of_thought": "secret reasoning",
        "questions": valid_retry["questions"],
    }
    llm_cot = StubQuestionLLM([with_hidden_cot, valid_retry])
    result_cot = plan_viva_questions(analysis, llm_client=llm_cot)
    assert result_cot.used_fallback is False
    assert result_cot.llm_attempts == 2


def test_llm_exception_retries_once_then_uses_deterministic_fallback() -> None:
    analysis = _make_analysis(3)
    llm = StubQuestionLLM([TimeoutError("timed out"), RuntimeError("still failing")])

    result = plan_viva_questions(analysis, llm_client=llm)

    assert result.sufficient_evidence is True
    assert result.used_fallback is True
    assert result.llm_attempts == 2
    assert len(llm.calls) == 2
    assert len(result.questions) == 3
    for q in result.questions:
        assert validate_code_evidence(q.evidence, analysis).is_valid is True
