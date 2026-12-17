"""Groq Whisper transcription client and repo-aware speech correction (Sections 6.1 & 6.2)."""

from __future__ import annotations

import difflib
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

import httpx

from app.services.exam.models import SpeechCorrectionSuggestion

logger = logging.getLogger(__name__)

_GROQ_TRANSCRIPTION_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
_MAX_WHISPER_PROMPT_TOKENS = 224


class TranscriptionUnavailableError(RuntimeError):
    """Raised when Groq Whisper is unconfigured or fails safely."""


@dataclass(frozen=True, slots=True)
class TranscriptionResult:
    """Official Whisper verbose_json output + quality assessment."""

    raw_text: str
    stt_quality: str  # "clear" | "unclear"
    avg_logprob: float | None = None
    no_speech_prob: float | None = None
    segments: list[dict[str, Any]] = field(default_factory=list)


class SpeechTranscriber(Protocol):
    def transcribe(
        self,
        *,
        audio_bytes: bytes,
        filename: str,
        content_type: str,
        vocab_words: Sequence[str],
    ) -> TranscriptionResult:
        """Transcribe complete audio recording with repo-aware prompt."""


def build_whisper_prompt(
    vocab_words: Sequence[str],
    *,
    max_tokens: int = _MAX_WHISPER_PROMPT_TOKENS,
) -> str:
    """Build a Whisper prompt string from repo identifiers within Whisper's 224-token limit."""
    selected: list[str] = []
    token_budget = 0
    seen: set[str] = set()
    for word in vocab_words:
        cleaned = word.strip()
        if not cleaned or cleaned in seen:
            continue
        # Approximate token count conservatively: sub-tokens on underscores/dots/spaces + separator
        est_tokens = max(1, len(re.findall(r"[A-Za-z0-9]+|[^A-Za-z0-9\s]", cleaned))) + 1
        if token_budget + est_tokens > max_tokens:
            break
        seen.add(cleaned)
        selected.append(cleaned)
        token_budget += est_tokens
    if not selected:
        return "Python code explanation."
    return "Code symbols: " + ", ".join(selected[:max_tokens])


def assess_stt_quality(
    text: str,
    segments: Sequence[dict[str, Any]],
) -> tuple[str, float | None, float | None]:
    """Flag audio as unclear when avg_logprob < -0.8 or no_speech_prob > 0.6 across most segments."""
    if not text.strip():
        return "unclear", None, 1.0

    logprobs = [float(s["avg_logprob"]) for s in segments if isinstance(s.get("avg_logprob"), (int, float))]
    no_speech_probs = [
        float(s["no_speech_prob"]) for s in segments if isinstance(s.get("no_speech_prob"), (int, float))
    ]

    mean_logprob = round(sum(logprobs) / len(logprobs), 4) if logprobs else None
    mean_no_speech = round(sum(no_speech_probs) / len(no_speech_probs), 4) if no_speech_probs else None

    if segments:
        bad_lp = sum(1 for lp in logprobs if lp < -0.8)
        bad_ns = sum(1 for ns in no_speech_probs if ns > 0.6)
        if (logprobs and bad_lp > len(logprobs) / 2) or (no_speech_probs and bad_ns > len(no_speech_probs) / 2):
            return "unclear", mean_logprob, mean_no_speech
    elif (mean_logprob is not None and mean_logprob < -0.8) or (
        mean_no_speech is not None and mean_no_speech > 0.6
    ):
        return "unclear", mean_logprob, mean_no_speech

    return "clear", mean_logprob, mean_no_speech


class GroqWhisperTranscriber:
    """Calls Groq `whisper-large-v3-turbo` with `response_format='verbose_json'`."""

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "whisper-large-v3-turbo",
        timeout_seconds: float = 30.0,
        http_client_factory: Callable[..., httpx.Client] = httpx.Client,
    ) -> None:
        self._api_key = api_key.strip()
        self._model = model.strip() or "whisper-large-v3-turbo"
        self._timeout = timeout_seconds
        self._http_client_factory = http_client_factory

    def transcribe(
        self,
        *,
        audio_bytes: bytes,
        filename: str,
        content_type: str,
        vocab_words: Sequence[str],
    ) -> TranscriptionResult:
        if not self._api_key:
            raise TranscriptionUnavailableError("GROQ_API_KEY is not configured on the server.")
        if not audio_bytes:
            raise TranscriptionUnavailableError("Audio recording was empty.")

        prompt = build_whisper_prompt(vocab_words)
        try:
            with self._http_client_factory(timeout=self._timeout) as client:
                resp = client.post(
                    _GROQ_TRANSCRIPTION_URL,
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    data={
                        "model": self._model,
                        "response_format": "verbose_json",
                        "prompt": prompt,
                    },
                    files={"file": (filename or "answer.webm", audio_bytes, content_type or "audio/webm")},
                )
        except httpx.HTTPError as exc:
            logger.warning("Groq Whisper transport error (%s)", type(exc).__name__)
            raise TranscriptionUnavailableError("Speech transcription request failed.") from exc

        if resp.status_code != 200:
            logger.warning("Groq Whisper returned HTTP %s", resp.status_code)
            raise TranscriptionUnavailableError(
                f"Speech transcription service returned status {resp.status_code}."
            )

        try:
            payload = resp.json()
        except ValueError as exc:
            raise TranscriptionUnavailableError("Speech transcription returned invalid JSON.") from exc

        raw_text = str(payload.get("text", "")).strip()
        segments = payload.get("segments") if isinstance(payload.get("segments"), list) else []
        stt_quality, avg_lp, no_sp = assess_stt_quality(raw_text, segments)
        return TranscriptionResult(
            raw_text=raw_text,
            stt_quality=stt_quality,
            avg_logprob=avg_lp,
            no_speech_prob=no_sp,
            segments=segments,
        )


def _spoken_variants_for_symbol(symbol: str) -> list[str]:
    """Generate natural spoken equivalents for Python identifiers (e.g. `apply_discount` -> `apply discount`)."""
    base = symbol.split(".")[-1]
    variants = {base.lower()}
    if "_" in base:
        variants.add(base.replace("_", " ").lower())
    # Split CamelCase like ValueError -> value error
    camel = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", base).lower()
    variants.add(camel)
    return [v for v in variants if len(v) >= 4]


def suggest_symbol_corrections(
    raw_text: str,
    vocab_words: Sequence[str],
) -> list[SpeechCorrectionSuggestion]:
    """Find close spoken matches for repository function/library names without changing raw_text."""
    if not raw_text.strip() or not vocab_words:
        return []

    suggestions: list[SpeechCorrectionSuggestion] = []
    seen_phrases: set[str] = set()
    words = re.findall(r"[A-Za-z0-9_]+", raw_text)
    if not words:
        return []

    # Candidate n-grams (1, 2, and 3 words) in the transcript
    ngrams: list[str] = []
    for n in (3, 2, 1):
        for i in range(0, len(words) - n + 1):
            ngrams.append(" ".join(words[i : i + n]))

    idx = 0
    for symbol in vocab_words:
        short = symbol.split(".")[-1]
        if len(short) < 4:
            continue
        # Skip if exact symbol is already present in raw_text
        if re.search(rf"\b{re.escape(short)}\b", raw_text):
            continue

        variants = _spoken_variants_for_symbol(short)
        matched_phrase: str | None = None

        # Pass 1: exact case/spoken-variant matches across n-grams
        for gram in ngrams:
            gram_lower = gram.lower()
            if gram_lower in seen_phrases:
                continue
            if (gram_lower == short.lower() and gram != short) or any(gram_lower == v for v in variants):
                matched_phrase = gram
                break

        # Pass 2: fuzzy match on matching word-count n-grams only
        if matched_phrase is None:
            for v in variants:
                v_word_count = len(v.split())
                same_len_grams = [g for g in ngrams if len(g.split()) == v_word_count]
                for gram in same_len_grams:
                    gram_lower = gram.lower()
                    if gram_lower in seen_phrases or len(gram_lower) < 6:
                        continue
                    if difflib.SequenceMatcher(None, gram_lower, v).ratio() >= 0.86:
                        matched_phrase = gram
                        break
                if matched_phrase is not None:
                    break

        if matched_phrase is not None:
            idx += 1
            seen_phrases.add(matched_phrase.lower())
            suggestions.append(
                SpeechCorrectionSuggestion(
                    suggestion_id=f"corr_{idx}",
                    spoken_phrase=matched_phrase,
                    symbol_name=short,
                )
            )

    return suggestions


def apply_accepted_corrections(
    raw_text: str,
    suggestions: Sequence[SpeechCorrectionSuggestion],
    accepted_ids: set[str],
) -> tuple[str, list[SpeechCorrectionSuggestion]]:
    """Apply only explicitly accepted speech corrections; return `(final_text, updated_suggestions)`."""
    updated_text = raw_text
    updated_suggestions: list[SpeechCorrectionSuggestion] = []

    for item in suggestions:
        is_accepted = item.suggestion_id in accepted_ids
        updated_suggestions.append(item.model_copy(update={"accepted": is_accepted}))
        if is_accepted:
            pattern = re.compile(rf"\b{re.escape(item.spoken_phrase)}\b", re.IGNORECASE)
            updated_text = pattern.sub(item.symbol_name, updated_text, count=1)

    return updated_text, updated_suggestions
