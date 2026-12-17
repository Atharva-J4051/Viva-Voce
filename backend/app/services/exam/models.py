"""Domain models for Round 2 VivaVoce exam, facts, coverage matrix, audio, and judge console."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.services.viva.models import CognitiveTier


class ExamStrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ExamState(str, Enum):
    CREATED = "created"
    ANALYZING = "analyzing"
    READY = "ready"
    CONSENTED = "consented"
    ROUND1 = "round1"
    WAITING_JUDGE = "waiting_judge"
    ROUND2 = "round2"
    NOT_PASSED = "not_passed"
    COMPLETE = "complete"
    FINALIZED = "finalized"


class TrafficLight(str, Enum):
    GREY = "grey"
    RED = "red"
    GREEN = "green"
    AMBER = "amber"


class AnswerJobStatus(str, Enum):
    RECORDED = "recorded"
    TRANSCRIBING = "transcribing"
    CHECKING_CLAIMS = "checking_claims"
    SCORING = "scoring"
    SCORED = "scored"
    NEEDS_REVIEW = "needs_review"


class CellStatus(str, Enum):
    NOT_ASKED = "not_asked"
    STRONG = "strong"
    PARTIAL = "partial"
    WEAK = "weak"
    NEEDS_REVIEW = "needs_review"


class Round1Decision(str, Enum):
    PASSED = "passed"
    NOT_PASSED = "not_passed"
    WAITING = "waiting"


class FactRecord(ExamStrictModel):
    fact_id: str
    module: str
    function: str
    kind: str
    value: dict[str, Any] = Field(default_factory=dict)
    file: str
    start: int
    end: int
    sentence: str


class KeyPointRecord(ExamStrictModel):
    fact_id: str
    description: str


class ExamQuestionRecord(ExamStrictModel):
    question_id: str
    round: int = Field(..., ge=1, le=2)
    module: str
    function_name: str
    tier: CognitiveTier
    text: str
    plain_english: str
    key_points: list[KeyPointRecord] = Field(default_factory=list)
    good_answer: str
    hints: list[str] = Field(..., min_length=2, max_length=2)
    file: str
    start: int
    end: int
    snippet: str
    is_followup: bool = False
    parent_question_id: str | None = None


class SpeechCorrectionSuggestion(ExamStrictModel):
    suggestion_id: str
    spoken_phrase: str
    symbol_name: str
    accepted: bool | None = None


class ClaimRecord(ExamStrictModel):
    claim_id: str
    answer_id: str
    quote: str
    predicate: str
    target: str
    polarity: str
    verdict: str
    fact_ids: list[str] = Field(default_factory=list)
    lines: list[int] = Field(default_factory=list)
    explanation: str = ""


class ScoreBreakdown(ExamStrictModel):
    correctness: float = Field(..., ge=0.0, le=4.0)
    correctness_source: str = "Verified (AST)"
    completeness: float = Field(..., ge=0.0, le=2.0)
    completeness_source: str = "AI judgement"
    consistency: float = Field(..., ge=0.0, le=2.0)
    consistency_source: str = "Verified (AST)"
    depth: float = Field(..., ge=0.0, le=2.0)
    depth_source: str = "AI judgement"


class ScoreRecord(ExamStrictModel):
    answer_id: str
    parts: ScoreBreakdown
    hint_deduction: float = Field(default=0.0, ge=0.0)
    ai_total: float | None = Field(default=None, ge=0.0, le=10.0)
    light: TrafficLight
    needs_review_reason: str | None = None
    covered_key_points: list[str] = Field(default_factory=list)
    missed_key_points: list[str] = Field(default_factory=list)
    depth_quotes: list[str] = Field(default_factory=list)
    judge_total: float | None = Field(default=None, ge=0.0, le=10.0)
    judge_reason: str | None = None


class AnswerRecord(ExamStrictModel):
    answer_id: str
    question_id: str
    round: int = Field(..., ge=1, le=2)
    mode: str  # "typed" | "voice"
    audio_path: str | None = None
    raw_text: str
    final_text: str
    stt_quality: str = "clear"  # "clear" | "unclear" | "typed"
    avg_logprob: float | None = None
    no_speech_prob: float | None = None
    corrections: list[SpeechCorrectionSuggestion] = Field(default_factory=list)
    hints_used: int = Field(default=0, ge=0, le=2)
    revealed_hints: list[str] = Field(default_factory=list)
    status: AnswerJobStatus = AnswerJobStatus.RECORDED
    claims: list[ClaimRecord] = Field(default_factory=list)
    score: ScoreRecord | None = None
    followup_prompt: str | None = None
    followup_answer_text: str | None = None
    created_at: datetime


class IntegrityIncident(ExamStrictModel):
    incident_id: str
    session_id: str
    type: str  # "tab_switch" | "fullscreen_exit" | "blur" | "paste" | "copy" | "cut" | "drop" | "contextmenu" | "bulk_input" | "heartbeat_gap"
    start: datetime
    offset_seconds: int = Field(..., ge=0)
    duration_seconds: int = Field(default=0, ge=0)
    detail: str = ""


class CoverageCell(ExamStrictModel):
    module: str
    tier: CognitiveTier
    status: CellStatus = CellStatus.NOT_ASKED
    score: float | None = None
    question_id: str | None = None


class RoundConsistencyNote(ExamStrictModel):
    module: str
    function_name: str
    round1_quote: str
    round2_quote: str
    note: str


class ExamSessionRecord(ExamStrictModel):
    id: str
    student: str = "Student"
    repo_url: str
    repo_name: str
    state: ExamState = ExamState.CREATED
    paused: bool = False
    pause_reason: str | None = None
    seed: int
    pass_mark: float = Field(default=6.0, ge=0.0, le=10.0)
    total_time_seconds: int = Field(default=720, ge=60)
    round_time_seconds: int = Field(default=360, ge=60)
    round1_started_at: datetime | None = None
    round2_started_at: datetime | None = None
    round1_decision: Round1Decision | None = None
    judge_unlock_reason: str | None = None
    is_python_repo: bool = True
    is_rehearsed_demo: bool = False
    active_tab_id: str | None = None
    last_heartbeat_at: datetime | None = None
    live_caption: str = ""
    consent_accepted: bool = False
    mic_tested: bool = False
    files_read_count: int = 0
    functions_found_count: int = 0
    warnings: list[str] = Field(default_factory=list)
    vocab_words: list[str] = Field(default_factory=list)
    modules: list[str] = Field(default_factory=list)
    facts: list[FactRecord] = Field(default_factory=list)
    question_pool: list[ExamQuestionRecord] = Field(default_factory=list)
    asked_question_ids: list[str] = Field(default_factory=list)
    active_question_id: str | None = None
    active_question_started_at: datetime | None = None
    answers: list[AnswerRecord] = Field(default_factory=list)
    incidents: list[IntegrityIncident] = Field(default_factory=list)
    coverage_cells: list[CoverageCell] = Field(default_factory=list)
    consistency_notes: list[RoundConsistencyNote] = Field(default_factory=list)
    judge_suggested_followups: dict[str, str] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime
