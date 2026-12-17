"""Tests for Phase 4: Groq Whisper transcription, quality thresholds, and repo-aware corrections."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import httpx
import pytest

_BACKEND_DIR = str(Path(__file__).resolve().parents[1])
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)

from app.services.exam.transcription import (
    GroqWhisperTranscriber,
    TranscriptionUnavailableError,
    apply_accepted_corrections,
    assess_stt_quality,
    build_whisper_prompt,
    suggest_symbol_corrections,
)


def test_build_whisper_prompt_respects_224_token_budget() -> None:
    vocab = [f"very_long_symbol_name_{i}_handler" for i in range(120)]
    prompt = build_whisper_prompt(vocab)
    assert prompt.startswith("Code symbols: ")
    # Rough token count stays <= 224
    assert len(prompt.split(",")) < 90


def test_groq_whisper_transcriber_sends_verbose_json_and_detects_unclear_audio() -> None:
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "text": "It checks cart and calls apply discount.",
                "segments": [
                    {"avg_logprob": -0.35, "no_speech_prob": 0.05},
                    {"avg_logprob": -0.42, "no_speech_prob": 0.12},
                ],
            },
        )

    transport = httpx.MockTransport(handler)
    transcriber = GroqWhisperTranscriber(
        api_key="test-groq-key",
        http_client_factory=lambda **kw: httpx.Client(transport=transport, **kw),
    )
    res = transcriber.transcribe(
        audio_bytes=b"WEBM_AUDIO_BYTES",
        filename="answer.webm",
        content_type="audio/webm",
        vocab_words=["checkout", "apply_discount", "ValueError"],
    )
    assert len(captured) == 1
    body_bytes = captured[0].content
    assert b"whisper-large-v3-turbo" in body_bytes
    assert b"verbose_json" in body_bytes
    assert b"apply_discount" in body_bytes
    assert res.stt_quality == "clear"
    assert res.raw_text == "It checks cart and calls apply discount."

    # Segment quality checks for mumbled / silent audio
    q_low_lp, lp, _ = assess_stt_quality(
        "uh maybe something",
        [{"avg_logprob": -1.2, "no_speech_prob": 0.2}],
    )
    assert q_low_lp == "unclear"
    assert lp == -1.2

    q_no_speech, _, nsp = assess_stt_quality(
        "...",
        [{"avg_logprob": -0.4, "no_speech_prob": 0.85}],
    )
    assert q_no_speech == "unclear"
    assert nsp == 0.85

    # Missing key raises safely without fabricating transcript
    with pytest.raises(TranscriptionUnavailableError):
        GroqWhisperTranscriber(api_key="").transcribe(
            audio_bytes=b"123",
            filename="a.webm",
            content_type="audio/webm",
            vocab_words=[],
        )


def test_repo_aware_speech_correction_requires_explicit_acceptance() -> None:
    raw = "It checks coupon and calls apply discount and raises value error."
    suggestions = suggest_symbol_corrections(
        raw,
        ["checkout", "apply_discount", "ValueError", "is_valid"],
    )
    by_sym = {s.symbol_name: s for s in suggestions}
    assert "apply_discount" in by_sym
    assert by_sym["apply_discount"].spoken_phrase.lower() == "apply discount"
    assert "ValueError" in by_sym

    # Accept only apply_discount, reject ValueError
    final_text, updated = apply_accepted_corrections(
        raw,
        suggestions,
        accepted_ids={by_sym["apply_discount"].suggestion_id},
    )
    assert "apply_discount" in final_text
    assert "ValueError" not in final_text
    assert raw == "It checks coupon and calls apply discount and raises value error."
    assert any(u.symbol_name == "apply_discount" and u.accepted is True for u in updated)
    assert any(u.symbol_name == "ValueError" and u.accepted is False for u in updated)
