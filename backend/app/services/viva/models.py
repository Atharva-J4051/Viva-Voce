"""Pydantic v2 domain models for the VivaVoce AI viva session and evaluation module.

Strictly aligned with `docs/API_CONTRACT.md` (DRAFT).
"""

from __future__ import annotations

import re
from datetime import datetime
from enum import Enum
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator, model_validator

_MAIN_QUESTION_ID_RE = re.compile(r"^q_[1-9]\d*$")
_FOLLOWUP_ID_RE = re.compile(r"^(q_[1-9]\d*)_fu_1$")
_GITHUB_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def _strip_non_empty(value: str, field_name: str) -> str:
    stripped = value.strip()
    if not stripped:
        raise ValueError(f"{field_name} must not be empty or whitespace-only.")
    return stripped


def _validate_github_repo_url(value: str) -> str:
    url = _strip_non_empty(value, "repo_url")
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.netloc.lower() != "github.com":
        raise ValueError("repo_url must use https://github.com/<owner>/<repo>.")
    if parsed.query or parsed.fragment or parsed.params:
        raise ValueError("repo_url must not contain query parameters or fragments.")
    if parsed.username is not None or parsed.password is not None:
        raise ValueError("repo_url must not contain credentials.")

    parts = [part for part in parsed.path.strip("/").split("/") if part]
    if len(parts) != 2:
        raise ValueError("repo_url must specify exactly <owner>/<repo>.")
    for segment in parts:
        if segment in {".", ".."} or not _GITHUB_SEGMENT_RE.match(segment):
            raise ValueError(f"Invalid GitHub path segment in repo_url: {segment!r}.")
    return f"https://github.com/{parts[0]}/{parts[1]}"


def _validate_relative_file_path(value: str) -> str:
    path = _strip_non_empty(value, "file_path")
    if "\x00" in path:
        raise ValueError("file_path must not contain null bytes.")
    if path.startswith("/") or path.startswith("\\"):
        raise ValueError("file_path must be a relative path inside the repository.")
    if ":" in path.split("/")[0]:
        raise ValueError("file_path must not contain a drive prefix.")

    normalized_parts = path.replace("\\", "/").split("/")
    if any(part in {"", ".", ".."} for part in normalized_parts):
        raise ValueError("file_path must not contain empty, '.', or '..' path segments.")
    return "/".join(normalized_parts)


class StrictModel(BaseModel):
    """Base model forbidding unexpected extra fields (e.g., hidden reasoning)."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class SymbolType(str, Enum):
    FUNCTION = "function"
    METHOD = "method"
    CLASS = "class"
    MODULE_BLOCK = "module_block"


class CognitiveTier(str, Enum):
    CODE_WALKTHROUGH = "code_walkthrough"
    DESIGN_RATIONALE = "design_rationale"
    EDGE_CASE = "edge_case"
    MODIFICATION_CHALLENGE = "modification_challenge"


class SessionStatus(str, Enum):
    CREATED = "created"
    IN_PROGRESS = "in_progress"
    AWAITING_FOLLOWUP = "awaiting_followup"
    COMPLETED = "completed"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    FAILED = "failed"


class AnswerType(str, Enum):
    MAIN = "main"
    FOLLOWUP = "followup"


class InputMode(str, Enum):
    TYPED = "typed"
    VOICE_TRANSCRIPT = "voice_transcript"


class FollowUpTriggerReason(str, Enum):
    VAGUE = "vague"
    INCOMPLETE = "incomplete"
    INCONSISTENT = "inconsistent"


class AssessmentLabel(str, Enum):
    SUFFICIENT = "sufficient"
    INCOMPLETE = "incomplete"
    VAGUE = "vague"
    INCONSISTENT = "inconsistent"
    INCORRECT = "incorrect"
    NOT_ASSESSABLE = "not_assessable"


class RubricDimension(str, Enum):
    CONCEPTUAL_CLARITY = "conceptual_clarity"
    ARCHITECTURAL_REASONING = "architectural_reasoning"
    CODE_COMPREHENSION = "code_comprehension"
    EDGE_CASE_AWARENESS = "edge_case_awareness"


# ---------------------------------------------------------------------------
# Section 1: Repository Analysis Input & Code Evidence
# ---------------------------------------------------------------------------


class CodeHotspot(StrictModel):
    """Ranked code unit extracted by Krishna's analyzer with verified line bounds."""

    hotspot_id: str = Field(..., min_length=1)
    file_path: str = Field(..., min_length=1)
    language: str = Field(..., min_length=1)
    symbol_name: str = Field(..., min_length=1)
    symbol_type: SymbolType
    signature: str | None = None
    start_line: StrictInt = Field(..., ge=1)
    end_line: StrictInt = Field(..., ge=1)
    snippet: str = Field(..., min_length=1)
    line_count: StrictInt = Field(..., ge=1)
    hotspot_score: float = Field(..., ge=0.0, le=1.0)
    hotspot_reasons: list[str] = Field(default_factory=list)
    suggested_tiers: list[CognitiveTier] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)

    @field_validator("file_path")
    @classmethod
    def validate_file_path(cls, value: str) -> str:
        return _validate_relative_file_path(value)

    @model_validator(mode="after")
    def validate_line_bounds(self) -> CodeHotspot:
        if self.end_line < self.start_line:
            raise ValueError("end_line must be greater than or equal to start_line.")
        if self.end_line > self.line_count:
            raise ValueError("end_line must not exceed line_count.")
        return self


class RepoAnalysisOutput(StrictModel):
    """Curated repository analysis output produced by Krishna and consumed by Atharva."""

    repo_url: str
    default_branch: str | None = None
    supported_languages: list[str] = Field(default_factory=list)
    unsupported_files_count: StrictInt = Field(default=0, ge=0)
    warnings: list[str] = Field(default_factory=list)
    hotspots: list[CodeHotspot] = Field(default_factory=list)

    @field_validator("repo_url")
    @classmethod
    def validate_repo_url(cls, value: str) -> str:
        return _validate_github_repo_url(value)


class CodeReference(StrictModel):
    """Lightweight validated reference to a real repository symbol and line range."""

    file_path: str = Field(..., min_length=1)
    symbol_name: str = Field(..., min_length=1)
    start_line: StrictInt = Field(..., ge=1)
    end_line: StrictInt = Field(..., ge=1)

    @field_validator("file_path")
    @classmethod
    def validate_file_path(cls, value: str) -> str:
        return _validate_relative_file_path(value)

    @model_validator(mode="after")
    def validate_line_range(self) -> CodeReference:
        if self.end_line < self.start_line:
            raise ValueError("end_line must be greater than or equal to start_line.")
        return self


class CodeEvidence(CodeReference):
    """Validated code snippet and hotspot metadata attached to a viva question."""

    hotspot_id: str = Field(..., min_length=1)
    snippet: str = Field(..., min_length=1)


# ---------------------------------------------------------------------------
# Section 3, 4, 5, 6: Questions, Answers, Follow-Ups, and Evaluation
# ---------------------------------------------------------------------------


class VivaQuestion(StrictModel):
    """Grounded main viva question tied to verified repository code evidence."""

    question_id: str = Field(..., min_length=1)
    order: StrictInt = Field(..., ge=1)
    cognitive_tier: CognitiveTier
    prompt: str = Field(..., min_length=1)
    evidence: CodeEvidence
    expected_concepts: list[str] = Field(default_factory=list)

    @field_validator("question_id")
    @classmethod
    def validate_question_id_format(cls, value: str) -> str:
        if not _MAIN_QUESTION_ID_RE.match(value):
            raise ValueError("question_id must match main question format 'q_<n>' (e.g., 'q_1').")
        return value

    @model_validator(mode="after")
    def validate_question_order_consistency(self) -> VivaQuestion:
        expected_id = f"q_{self.order}"
        if self.question_id != expected_id:
            raise ValueError(
                f"question_id {self.question_id!r} must match order {self.order} ({expected_id!r})."
            )
        return self


class FollowUpQuestion(StrictModel):
    """Single targeted follow-up question (max 1 per main question)."""

    followup_id: str = Field(..., min_length=1)
    parent_question_id: str = Field(..., min_length=1)
    trigger_reason: FollowUpTriggerReason
    prompt: str = Field(..., min_length=1)
    evidence: CodeEvidence

    @field_validator("parent_question_id")
    @classmethod
    def validate_parent_id(cls, value: str) -> str:
        if not _MAIN_QUESTION_ID_RE.match(value):
            raise ValueError("parent_question_id must match main question format 'q_<n>'.")
        return value

    @field_validator("followup_id")
    @classmethod
    def validate_followup_id(cls, value: str) -> str:
        if not _FOLLOWUP_ID_RE.match(value):
            raise ValueError("followup_id must match '<parent_question_id>_fu_1' (e.g., 'q_1_fu_1').")
        return value

    @model_validator(mode="after")
    def validate_followup_parent_match(self) -> FollowUpQuestion:
        expected_id = f"{self.parent_question_id}_fu_1"
        if self.followup_id != expected_id:
            raise ValueError(
                f"followup_id {self.followup_id!r} must equal {expected_id!r} for parent {self.parent_question_id!r}."
            )
        return self


class SubmitAnswerRequest(StrictModel):
    """Student typed answer payload for a main question or its single follow-up."""

    question_id: str = Field(..., min_length=1)
    answer_type: AnswerType
    answer_text: str = Field(..., min_length=1, max_length=5000)
    input_mode: InputMode = InputMode.TYPED

    @model_validator(mode="after")
    def validate_question_id_for_answer_type(self) -> SubmitAnswerRequest:
        if self.answer_type == AnswerType.MAIN and not _MAIN_QUESTION_ID_RE.match(self.question_id):
            raise ValueError(
                "For answer_type 'main', question_id must be a main question ID (e.g., 'q_1')."
            )
        if self.answer_type == AnswerType.FOLLOWUP and not _FOLLOWUP_ID_RE.match(self.question_id):
            raise ValueError(
                "For answer_type 'followup', question_id must be a follow-up ID (e.g., 'q_1_fu_1')."
            )
        return self


class AnswerEvaluation(StrictModel):
    """Strict evaluation output comparing student answer with supplied code evidence."""

    turn_type: AnswerType
    assessment_label: AssessmentLabel
    comprehension_summary: str = Field(..., min_length=1)
    matched_concepts: list[str] = Field(default_factory=list)
    missing_or_inconsistent_points: list[str] = Field(default_factory=list)
    needs_followup: bool
    followup_prompt: str | None = None

    @model_validator(mode="after")
    def validate_followup_rules(self) -> AnswerEvaluation:
        trigger_labels = {
            AssessmentLabel.VAGUE,
            AssessmentLabel.INCOMPLETE,
            AssessmentLabel.INCONSISTENT,
        }
        if self.turn_type == AnswerType.FOLLOWUP:
            if self.needs_followup:
                raise ValueError("needs_followup must be False when turn_type is 'followup'.")
            if self.followup_prompt is not None:
                raise ValueError("followup_prompt must be None when turn_type is 'followup'.")
            return self

        if self.needs_followup:
            if self.assessment_label not in trigger_labels:
                raise ValueError(
                    "needs_followup can be True only when assessment_label is "
                    "'vague', 'incomplete', or 'inconsistent'."
                )
            if not self.followup_prompt:
                raise ValueError("followup_prompt must be provided when needs_followup is True.")
        elif self.followup_prompt is not None:
            raise ValueError("followup_prompt must be None when needs_followup is False.")
        return self


class QuestionTurn(StrictModel):
    """Recorded state for one main question and its optional single follow-up."""

    question_id: str = Field(..., min_length=1)
    main_answer: str | None = None
    main_input_mode: InputMode | None = None
    main_evaluation: AnswerEvaluation | None = None
    followup: FollowUpQuestion | None = None
    followup_answer: str | None = None
    followup_input_mode: InputMode | None = None
    followup_evaluation: AnswerEvaluation | None = None

    @field_validator("question_id")
    @classmethod
    def validate_question_id(cls, value: str) -> str:
        if not _MAIN_QUESTION_ID_RE.match(value):
            raise ValueError("question_id must match main question format 'q_<n>'.")
        return value

    @model_validator(mode="after")
    def validate_turn_consistency(self) -> QuestionTurn:
        if self.main_evaluation is not None:
            if self.main_answer is None:
                raise ValueError("main_answer must exist when main_evaluation is present.")
            if self.main_evaluation.turn_type != AnswerType.MAIN:
                raise ValueError("main_evaluation.turn_type must be 'main'.")

        if self.followup is not None:
            if self.main_evaluation is None or not self.main_evaluation.needs_followup:
                raise ValueError("followup requires a main_evaluation with needs_followup=True.")
            if self.followup.parent_question_id != self.question_id:
                raise ValueError("followup.parent_question_id must match turn question_id.")

        if self.followup_answer is not None and self.followup is None:
            raise ValueError("followup_answer cannot be set without a FollowUpQuestion.")

        if self.followup_evaluation is not None:
            if self.followup is None or self.followup_answer is None:
                raise ValueError(
                    "followup_evaluation requires both followup and followup_answer."
                )
            if self.followup_evaluation.turn_type != AnswerType.FOLLOWUP:
                raise ValueError("followup_evaluation.turn_type must be 'followup'.")
            if self.followup_evaluation.needs_followup:
                raise ValueError("followup_evaluation.needs_followup must be False.")
        return self


# ---------------------------------------------------------------------------
# Section 7: Transcript, 4-Dimension Rubric, and Final Report
# ---------------------------------------------------------------------------


class TranscriptFollowUp(StrictModel):
    """Transcript record of the single optional follow-up for a main question."""

    followup_id: str = Field(..., min_length=1)
    prompt: str = Field(..., min_length=1)
    student_answer: str = Field(..., min_length=1)
    assessment_label: AssessmentLabel
    comprehension_summary: str = Field(..., min_length=1)

    @field_validator("followup_id")
    @classmethod
    def validate_followup_id(cls, value: str) -> str:
        if not _FOLLOWUP_ID_RE.match(value):
            raise ValueError("followup_id must match 'q_<n>_fu_1'.")
        return value


class TranscriptEntry(StrictModel):
    """Ordered transcript entry for one main question and optional follow-up."""

    question_id: str = Field(..., min_length=1)
    order: StrictInt = Field(..., ge=1)
    cognitive_tier: CognitiveTier
    question_prompt: str = Field(..., min_length=1)
    student_answer: str = Field(..., min_length=1)
    assessment_label: AssessmentLabel
    comprehension_summary: str = Field(..., min_length=1)
    code_evidence: CodeReference
    followup: TranscriptFollowUp | None = None

    @field_validator("question_id")
    @classmethod
    def validate_question_id(cls, value: str) -> str:
        if not _MAIN_QUESTION_ID_RE.match(value):
            raise ValueError("question_id must match 'q_<n>'.")
        return value

    @model_validator(mode="after")
    def validate_entry_ids(self) -> TranscriptEntry:
        expected_question_id = f"q_{self.order}"
        if self.question_id != expected_question_id:
            raise ValueError(
                f"question_id {self.question_id!r} must match order {self.order} ({expected_question_id!r})."
            )
        if self.followup is not None:
            expected_followup_id = f"{self.question_id}_fu_1"
            if self.followup.followup_id != expected_followup_id:
                raise ValueError(
                    f"followup.followup_id {self.followup.followup_id!r} must equal {expected_followup_id!r}."
                )
        return self


class RubricDimensionScore(StrictModel):
    """Score (0-4) and evidence-backed rationale for one rubric dimension."""

    dimension: RubricDimension
    label: str = Field(..., min_length=1)
    score: StrictInt = Field(..., ge=0, le=4)
    insufficient_evidence: bool
    rationale: str = Field(..., min_length=1)
    transcript_refs: list[str] = Field(default_factory=list)
    code_evidence: list[CodeReference] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_score_and_evidence_flag(self) -> RubricDimensionScore:
        if self.insufficient_evidence and self.score != 0:
            raise ValueError("score must be 0 when insufficient_evidence is True.")
        if self.score == 0 and not self.insufficient_evidence:
            raise ValueError(
                "insufficient_evidence must be True when score is 0 (no assessable evidence)."
            )
        return self


class VivaReport(StrictModel):
    """Final 4-dimension rubric report generated only after session completion."""

    session_id: str = Field(..., min_length=1)
    repo_url: str
    generated_at: datetime
    overall_summary: str = Field(..., min_length=1)
    rubric: list[RubricDimensionScore] = Field(..., min_length=4, max_length=4)
    transcript: list[TranscriptEntry] = Field(..., min_length=1)
    limitations: list[str] = Field(..., min_length=1)
    human_review_note: str = Field(..., min_length=1)

    @field_validator("repo_url")
    @classmethod
    def validate_repo_url(cls, value: str) -> str:
        return _validate_github_repo_url(value)

    @model_validator(mode="after")
    def validate_all_four_dimensions(self) -> VivaReport:
        dimensions = [item.dimension for item in self.rubric]
        expected = {
            RubricDimension.CONCEPTUAL_CLARITY,
            RubricDimension.ARCHITECTURAL_REASONING,
            RubricDimension.CODE_COMPREHENSION,
            RubricDimension.EDGE_CASE_AWARENESS,
        }
        if len(set(dimensions)) != 4 or set(dimensions) != expected:
            raise ValueError(
                "rubric must contain each of the 4 required dimensions exactly once."
            )
        return self


# ---------------------------------------------------------------------------
# Section 2: Viva Session State
# ---------------------------------------------------------------------------


class VivaSession(StrictModel):
    """Stateful viva examination session tracked by Atharva's viva engine."""

    session_id: str = Field(..., min_length=1)
    repo_url: str
    status: SessionStatus
    created_at: datetime
    updated_at: datetime
    analysis_warnings: list[str] = Field(default_factory=list)
    questions: list[VivaQuestion] = Field(default_factory=list)
    current_question_index: StrictInt = Field(default=0, ge=0)
    turns: list[QuestionTurn] = Field(default_factory=list)
    report: VivaReport | None = None

    @field_validator("repo_url")
    @classmethod
    def validate_repo_url(cls, value: str) -> str:
        return _validate_github_repo_url(value)

    @model_validator(mode="after")
    def validate_session_invariants(self) -> VivaSession:
        question_ids = [question.question_id for question in self.questions]
        if len(set(question_ids)) != len(question_ids):
            raise ValueError("questions must have unique question_id values.")

        if self.questions and self.current_question_index >= len(self.questions):
            raise ValueError("current_question_index must be within range of questions.")

        if len(self.turns) > len(self.questions):
            raise ValueError("turns cannot exceed the number of planned questions.")

        for index, turn in enumerate(self.turns):
            if turn.question_id != self.questions[index].question_id:
                raise ValueError(
                    f"turns[{index}].question_id {turn.question_id!r} must match "
                    f"questions[{index}].question_id {self.questions[index].question_id!r}."
                )

        if self.status == SessionStatus.AWAITING_FOLLOWUP:
            if not self.questions or self.current_question_index >= len(self.turns):
                raise ValueError("awaiting_followup requires an active QuestionTurn.")
            active_turn = self.turns[self.current_question_index]
            if active_turn.followup is None or active_turn.followup_answer is not None:
                raise ValueError(
                    "awaiting_followup requires a pending FollowUpQuestion without an answer."
                )

        if self.status == SessionStatus.COMPLETED:
            if self.report is None:
                raise ValueError("report must be populated when status is 'completed'.")
            if self.report.session_id != self.session_id:
                raise ValueError("report.session_id must match session_id.")
            if self.report.repo_url != self.repo_url:
                raise ValueError("report.repo_url must match repo_url.")
        elif self.report is not None:
            raise ValueError("report must be None until session status is 'completed'.")

        return self
