"""Viva session state machine and progression engine for VivaVoce AI."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
from typing import Any, Protocol
from uuid import uuid4

from pydantic import ValidationError

from app.services.viva.evaluator import (
    AnswerEvaluatorLLM,
    create_followup_question,
    evaluate_followup_answer,
    evaluate_main_answer,
)
from app.services.viva.evidence_validator import ensure_valid_code_evidence
from app.services.viva.models import (
    AnswerEvaluation,
    AnswerType,
    AssessmentLabel,
    CodeReference,
    FollowUpQuestion,
    InputMode,
    QuestionTurn,
    RepoAnalysisOutput,
    SessionStatus,
    StrictModel,
    SubmitAnswerRequest,
    TranscriptEntry,
    TranscriptFollowUp,
    VivaQuestion,
    VivaReport,
    VivaSession,
)
from app.services.viva.question_planner import QuestionPlannerLLM, plan_viva_questions


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class SessionEngineError(Exception):
    """Base domain error aligned with API_CONTRACT.md ErrorResponse."""

    def __init__(
        self,
        *,
        code: str,
        status_code: int,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        self.code = code
        self.status_code = status_code
        self.message = message
        self.details = details or {}
        super().__init__(message)


class SessionNotFoundError(SessionEngineError):
    def __init__(self, session_id: str) -> None:
        super().__init__(
            code="SESSION_NOT_FOUND",
            status_code=404,
            message=f"Session {session_id!r} was not found.",
            details={"session_id": session_id},
        )


class InvalidSessionStateError(SessionEngineError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="INVALID_SESSION_STATE",
            status_code=409,
            message=message,
            details=details,
        )


class ReportNotReadyError(SessionEngineError):
    def __init__(self, session_id: str, status: SessionStatus) -> None:
        super().__init__(
            code="REPORT_NOT_READY",
            status_code=409,
            message=f"Report for session {session_id!r} is not ready (status: {status.value!r}).",
            details={"session_id": session_id, "status": status.value},
        )


class AnswerValidationError(SessionEngineError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            code="VALIDATION_ERROR",
            status_code=422,
            message=message,
            details=details,
        )


class ReportBuilder(Protocol):
    """Injectable external report-builder protocol (report generation lives outside this module)."""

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
        """Build a completed VivaReport from finished session turns and transcript."""


class SessionStore(Protocol):
    """Injectable storage interface for viva sessions and their source analyses."""

    def save(self, session: VivaSession, analysis: RepoAnalysisOutput | None = None) -> None:
        """Persist or update a session and optionally its RepoAnalysisOutput."""

    def get(self, session_id: str) -> VivaSession | None:
        """Return stored VivaSession or None."""

    def get_analysis(self, session_id: str) -> RepoAnalysisOutput | None:
        """Return stored RepoAnalysisOutput or None."""


class InMemorySessionStore:
    """Simple in-memory dictionary store for hackathon MVP."""

    def __init__(self) -> None:
        self._sessions: dict[str, VivaSession] = {}
        self._analyses: dict[str, RepoAnalysisOutput] = {}

    def save(self, session: VivaSession, analysis: RepoAnalysisOutput | None = None) -> None:
        self._sessions[session.session_id] = session
        if analysis is not None:
            self._analyses[session.session_id] = analysis

    def get(self, session_id: str) -> VivaSession | None:
        return self._sessions.get(session_id)

    def get_analysis(self, session_id: str) -> RepoAnalysisOutput | None:
        return self._analyses.get(session_id)


class SubmitAnswerOutcome(StrictModel):
    """Result returned after processing a main or follow-up answer."""

    session: VivaSession
    evaluation: AnswerEvaluation
    next_main_question: VivaQuestion | None = None
    next_followup: FollowUpQuestion | None = None


def build_transcript(session: VivaSession) -> list[TranscriptEntry]:
    """Build ordered TranscriptEntry items from all answered turns in a VivaSession."""
    entries: list[TranscriptEntry] = []
    for question, turn in zip(session.questions, session.turns):
        if turn.main_answer is None or turn.main_evaluation is None:
            continue

        followup_entry: TranscriptFollowUp | None = None
        if (
            turn.followup is not None
            and turn.followup_answer is not None
            and turn.followup_evaluation is not None
        ):
            followup_entry = TranscriptFollowUp(
                followup_id=turn.followup.followup_id,
                prompt=turn.followup.prompt,
                student_answer=turn.followup_answer,
                assessment_label=turn.followup_evaluation.assessment_label,
                comprehension_summary=turn.followup_evaluation.comprehension_summary,
            )

        entries.append(
            TranscriptEntry(
                question_id=question.question_id,
                order=question.order,
                cognitive_tier=question.cognitive_tier,
                question_prompt=question.prompt,
                student_answer=turn.main_answer,
                assessment_label=turn.main_evaluation.assessment_label,
                comprehension_summary=turn.main_evaluation.comprehension_summary,
                code_evidence=CodeReference(
                    file_path=question.evidence.file_path,
                    symbol_name=question.evidence.symbol_name,
                    start_line=question.evidence.start_line,
                    end_line=question.evidence.end_line,
                ),
                followup=followup_entry,
            )
        )
    return entries


_UNSET: Any = object()
_MANDATORY_FOLLOWUP_LABELS = {
    AssessmentLabel.INCOMPLETE,
    AssessmentLabel.VAGUE,
    AssessmentLabel.INCONSISTENT,
}


def _enforce_mandatory_followup(
    question: VivaQuestion,
    evaluation: AnswerEvaluation,
) -> AnswerEvaluation:
    """Ensure incomplete/vague/inconsistent main answers always trigger one follow-up."""
    if evaluation.assessment_label not in _MANDATORY_FOLLOWUP_LABELS:
        return evaluation
    if evaluation.needs_followup and evaluation.followup_prompt:
        return evaluation

    ev = question.evidence
    location = f"`{ev.symbol_name}` (`{ev.file_path}`, lines {ev.start_line}-{ev.end_line})"
    if evaluation.missing_or_inconsistent_points:
        gap = evaluation.missing_or_inconsistent_points[0]
        prompt = (
            f"Looking at {location}, could you specifically clarify or address: {gap}"
        )
    else:
        prompt = (
            f"Looking at {location}, could you walk through the exact behavior and "
            f"clarify any missing details in your explanation?"
        )

    return AnswerEvaluation(
        turn_type=evaluation.turn_type,
        assessment_label=evaluation.assessment_label,
        comprehension_summary=evaluation.comprehension_summary,
        matched_concepts=list(evaluation.matched_concepts),
        missing_or_inconsistent_points=list(evaluation.missing_or_inconsistent_points),
        needs_followup=True,
        followup_prompt=prompt,
    )


class VivaSessionEngine:
    """Orchestrates viva session lifecycle, answer progression, and transcript preservation."""

    def __init__(
        self,
        *,
        store: SessionStore | None = None,
        question_llm: QuestionPlannerLLM | None = None,
        evaluator_llm: AnswerEvaluatorLLM | None = None,
        report_builder: ReportBuilder | None = _UNSET,
    ) -> None:
        self._store: SessionStore = store or InMemorySessionStore()
        self._question_llm = question_llm
        self._evaluator_llm = evaluator_llm
        if report_builder is _UNSET:
            from app.services.viva.report_builder import VivaReportBuilder

            self._report_builder: ReportBuilder | None = VivaReportBuilder()
        else:
            self._report_builder = report_builder

    def create_session(
        self,
        analysis: RepoAnalysisOutput,
        *,
        session_id: str | None = None,
        min_questions: int = 3,
        max_questions: int = 4,
    ) -> VivaSession:
        """Create a VivaSession from RepoAnalysisOutput via created -> in_progress / insufficient_evidence / failed."""
        sid = session_id or str(uuid4())
        now = _utc_now()

        # Initial CREATED state before planning runs.
        created_session = VivaSession(
            session_id=sid,
            repo_url=analysis.repo_url,
            status=SessionStatus.CREATED,
            created_at=now,
            updated_at=now,
            analysis_warnings=list(analysis.warnings),
            questions=[],
            current_question_index=0,
            turns=[],
            report=None,
        )
        self._store.save(created_session, analysis)

        try:
            plan = plan_viva_questions(
                analysis,
                llm_client=self._question_llm,
                min_questions=min_questions,
                max_questions=max_questions,
            )
        except Exception as exc:
            failed_session = created_session.model_copy(
                update={
                    "status": SessionStatus.FAILED,
                    "updated_at": _utc_now(),
                    "analysis_warnings": [*created_session.analysis_warnings, f"Session creation failed: {exc}"],
                }
            )
            self._store.save(failed_session, analysis)
            return failed_session

        if not plan.sufficient_evidence:
            insufficient_session = created_session.model_copy(
                update={
                    "status": SessionStatus.INSUFFICIENT_EVIDENCE,
                    "updated_at": _utc_now(),
                    "analysis_warnings": plan.warnings,
                    "questions": [],
                    "current_question_index": 0,
                    "turns": [],
                    "report": None,
                }
            )
            self._store.save(insufficient_session, analysis)
            return insufficient_session

        in_progress_session = VivaSession(
            session_id=sid,
            repo_url=analysis.repo_url,
            status=SessionStatus.IN_PROGRESS,
            created_at=created_session.created_at,
            updated_at=_utc_now(),
            analysis_warnings=plan.warnings,
            questions=plan.questions,
            current_question_index=0,
            turns=[],
            report=None,
        )
        self._store.save(in_progress_session, analysis)
        return in_progress_session

    def get_session(self, session_id: str) -> VivaSession:
        session = self._store.get(session_id)
        if session is None:
            raise SessionNotFoundError(session_id)
        return session

    def get_active_prompt(self, session_id: str) -> VivaQuestion | FollowUpQuestion | None:
        """Return the currently active main question or pending follow-up, or None if not active."""
        session = self.get_session(session_id)
        if session.status == SessionStatus.IN_PROGRESS:
            return session.questions[session.current_question_index]
        if session.status == SessionStatus.AWAITING_FOLLOWUP:
            return session.turns[session.current_question_index].followup
        return None

    def get_transcript(self, session_id: str) -> list[TranscriptEntry]:
        session = self.get_session(session_id)
        return build_transcript(session)

    def get_report(self, session_id: str) -> VivaReport:
        session = self.get_session(session_id)
        if session.status != SessionStatus.COMPLETED or session.report is None:
            raise ReportNotReadyError(session_id, session.status)
        return session.report

    def mark_failed(self, session_id: str, reason: str | None = None) -> VivaSession:
        """Transition a session into FAILED status if an unrecoverable error occurs."""
        session = self.get_session(session_id)
        if session.status == SessionStatus.COMPLETED:
            raise InvalidSessionStateError(
                "Cannot mark an already completed session as failed.",
                details={"session_id": session_id, "status": session.status.value},
            )
        warnings = list(session.analysis_warnings)
        if reason and reason.strip():
            warnings.append(reason.strip())
        failed = VivaSession(
            session_id=session.session_id,
            repo_url=session.repo_url,
            status=SessionStatus.FAILED,
            created_at=session.created_at,
            updated_at=_utc_now(),
            analysis_warnings=warnings,
            questions=session.questions,
            current_question_index=session.current_question_index,
            turns=session.turns,
            report=None,
        )
        self._store.save(failed)
        return failed

    def submit_answer(
        self,
        session_id: str,
        submission: SubmitAnswerRequest | Mapping[str, Any],
    ) -> SubmitAnswerOutcome:
        """Validate and process a main or follow-up typed answer and advance session state."""
        session = self.get_session(session_id)

        if session.status not in {SessionStatus.IN_PROGRESS, SessionStatus.AWAITING_FOLLOWUP}:
            raise InvalidSessionStateError(
                f"Cannot submit answers when session status is {session.status.value!r}.",
                details={"session_id": session_id, "status": session.status.value},
            )

        request = self._parse_submission(session, submission)
        analysis = self._store.get_analysis(session_id)

        if session.status == SessionStatus.IN_PROGRESS:
            return self._handle_main_answer(session, request, analysis)
        return self._handle_followup_answer(session, request, analysis)

    def _parse_submission(
        self,
        session: VivaSession,
        submission: SubmitAnswerRequest | Mapping[str, Any],
    ) -> SubmitAnswerRequest:
        if isinstance(submission, SubmitAnswerRequest):
            return submission
        if not isinstance(submission, Mapping):
            raise AnswerValidationError("Submission payload must be a SubmitAnswerRequest or mapping.")

        raw = dict(submission)
        raw_text = raw.get("answer_text")
        if not isinstance(raw_text, str) or not raw_text.strip() or len(raw_text.strip()) > 5000:
            try:
                SubmitAnswerRequest.model_validate(raw)
            except ValidationError as exc:
                raise AnswerValidationError(
                    "Invalid answer_text in submission payload.",
                    details={"errors": exc.errors()},
                ) from exc

        # Validate answer_type/question_id compatibility against active state as 409.
        raw_answer_type = raw.get("answer_type")
        raw_question_id = raw.get("question_id")
        if raw_answer_type in {AnswerType.MAIN.value, AnswerType.MAIN, AnswerType.FOLLOWUP.value, AnswerType.FOLLOWUP}:
            expected_type = (
                AnswerType.MAIN if session.status == SessionStatus.IN_PROGRESS else AnswerType.FOLLOWUP
            )
            normalized_type = raw_answer_type.value if isinstance(raw_answer_type, AnswerType) else raw_answer_type
            if normalized_type != expected_type.value:
                raise InvalidSessionStateError(
                    f"Expected answer_type {expected_type.value!r} while session is {session.status.value!r}.",
                    details={"expected_answer_type": expected_type.value, "got": raw_answer_type},
                )
            if isinstance(raw_question_id, str):
                expected_id = self._expected_active_question_id(session)
                if raw_question_id.strip() != expected_id:
                    raise InvalidSessionStateError(
                        f"Expected question_id {expected_id!r}, got {raw_question_id!r}.",
                        details={"expected_question_id": expected_id, "got": raw_question_id},
                    )

        try:
            return SubmitAnswerRequest.model_validate(raw)
        except ValidationError as exc:
            raise AnswerValidationError(
                "Invalid answer submission payload.",
                details={"errors": exc.errors()},
            ) from exc

    def _expected_active_question_id(self, session: VivaSession) -> str:
        if session.status == SessionStatus.IN_PROGRESS:
            return session.questions[session.current_question_index].question_id
        active_followup = session.turns[session.current_question_index].followup
        if active_followup is None:
            raise InvalidSessionStateError("No active follow-up question found.")
        return active_followup.followup_id

    def _handle_main_answer(
        self,
        session: VivaSession,
        request: SubmitAnswerRequest,
        analysis: RepoAnalysisOutput | None,
    ) -> SubmitAnswerOutcome:
        if request.answer_type != AnswerType.MAIN:
            raise InvalidSessionStateError(
                "Must submit answer_type='main' while session is in_progress.",
                details={"status": session.status.value},
            )

        idx = session.current_question_index
        active_question = session.questions[idx]

        if request.question_id != active_question.question_id:
            raise InvalidSessionStateError(
                f"Expected question_id {active_question.question_id!r}, got {request.question_id!r}.",
                details={"expected_question_id": active_question.question_id, "got": request.question_id},
            )

        if len(session.turns) > idx:
            raise InvalidSessionStateError(
                f"Main question {active_question.question_id!r} has already been answered.",
                details={"question_id": active_question.question_id},
            )

        if analysis is not None:
            ensure_valid_code_evidence(
                active_question.evidence,
                analysis,
                expected_repo_url=session.repo_url,
            )

        raw_evaluation = evaluate_main_answer(
            active_question,
            request.answer_text,
            llm_client=self._evaluator_llm,
            analysis=analysis,
        )
        evaluation = _enforce_mandatory_followup(active_question, raw_evaluation)

        followup = create_followup_question(active_question, evaluation)
        turn = QuestionTurn(
            question_id=active_question.question_id,
            main_answer=request.answer_text,
            main_input_mode=request.input_mode,
            main_evaluation=evaluation,
            followup=followup,
        )
        updated_turns = [*session.turns, turn]

        if followup is not None:
            next_session = VivaSession(
                session_id=session.session_id,
                repo_url=session.repo_url,
                status=SessionStatus.AWAITING_FOLLOWUP,
                created_at=session.created_at,
                updated_at=_utc_now(),
                analysis_warnings=session.analysis_warnings,
                questions=session.questions,
                current_question_index=idx,
                turns=updated_turns,
                report=None,
            )
            self._store.save(next_session)
            return SubmitAnswerOutcome(
                session=next_session,
                evaluation=evaluation,
                next_main_question=None,
                next_followup=followup,
            )

        return self._advance_or_complete(session, updated_turns, evaluation)

    def _handle_followup_answer(
        self,
        session: VivaSession,
        request: SubmitAnswerRequest,
        analysis: RepoAnalysisOutput | None,
    ) -> SubmitAnswerOutcome:
        if request.answer_type != AnswerType.FOLLOWUP:
            raise InvalidSessionStateError(
                "Must submit answer_type='followup' while awaiting_followup.",
                details={"status": session.status.value},
            )

        idx = session.current_question_index
        if idx >= len(session.turns):
            raise InvalidSessionStateError("Active turn is missing for awaiting_followup.")

        active_question = session.questions[idx]
        active_turn = session.turns[idx]

        if active_turn.followup is None:
            raise InvalidSessionStateError("Session is awaiting_followup but no FollowUpQuestion exists.")
        if active_turn.followup_answer is not None:
            raise InvalidSessionStateError(
                f"Follow-up {active_turn.followup.followup_id!r} has already been answered."
            )
        if request.question_id != active_turn.followup.followup_id:
            raise InvalidSessionStateError(
                f"Expected follow-up question_id {active_turn.followup.followup_id!r}, "
                f"got {request.question_id!r}.",
                details={
                    "expected_question_id": active_turn.followup.followup_id,
                    "got": request.question_id,
                },
            )
        if active_turn.main_answer is None:
            raise InvalidSessionStateError("Cannot evaluate follow-up without a recorded main answer.")

        if analysis is not None:
            ensure_valid_code_evidence(
                active_turn.followup.evidence,
                analysis,
                expected_repo_url=session.repo_url,
            )

        evaluation = evaluate_followup_answer(
            active_question,
            active_turn.main_answer,
            active_turn.followup,
            request.answer_text,
            llm_client=self._evaluator_llm,
            analysis=analysis,
        )

        updated_turn = QuestionTurn(
            question_id=active_turn.question_id,
            main_answer=active_turn.main_answer,
            main_input_mode=active_turn.main_input_mode,
            main_evaluation=active_turn.main_evaluation,
            followup=active_turn.followup,
            followup_answer=request.answer_text,
            followup_input_mode=request.input_mode,
            followup_evaluation=evaluation,
        )
        updated_turns = [*session.turns[:idx], updated_turn]
        return self._advance_or_complete(session, updated_turns, evaluation)

    def _advance_or_complete(
        self,
        session: VivaSession,
        updated_turns: list[QuestionTurn],
        last_evaluation: AnswerEvaluation,
    ) -> SubmitAnswerOutcome:
        idx = session.current_question_index
        if idx < len(session.questions) - 1:
            next_index = idx + 1
            next_session = VivaSession(
                session_id=session.session_id,
                repo_url=session.repo_url,
                status=SessionStatus.IN_PROGRESS,
                created_at=session.created_at,
                updated_at=_utc_now(),
                analysis_warnings=session.analysis_warnings,
                questions=session.questions,
                current_question_index=next_index,
                turns=updated_turns,
                report=None,
            )
            self._store.save(next_session)
            return SubmitAnswerOutcome(
                session=next_session,
                evaluation=last_evaluation,
                next_main_question=next_session.questions[next_index],
                next_followup=None,
            )

        if self._report_builder is None:
            raise SessionEngineError(
                code="REPORT_BUILDER_NOT_CONFIGURED",
                status_code=500,
                message="An injected report_builder is required to finalize a completed session.",
                details={"session_id": session.session_id},
            )

        draft_completed = session.model_copy(
            update={"turns": updated_turns, "updated_at": _utc_now()}
        )
        transcript = build_transcript(draft_completed)
        report = self._report_builder.build_report(
            session_id=session.session_id,
            repo_url=session.repo_url,
            questions=session.questions,
            turns=updated_turns,
            transcript=transcript,
            analysis_warnings=session.analysis_warnings,
        )
        completed_session = VivaSession(
            session_id=session.session_id,
            repo_url=session.repo_url,
            status=SessionStatus.COMPLETED,
            created_at=session.created_at,
            updated_at=_utc_now(),
            analysis_warnings=session.analysis_warnings,
            questions=session.questions,
            current_question_index=idx,
            turns=updated_turns,
            report=report,
        )
        self._store.save(completed_session)
        return SubmitAnswerOutcome(
            session=completed_session,
            evaluation=last_evaluation,
            next_main_question=None,
            next_followup=None,
        )
