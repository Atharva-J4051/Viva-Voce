"""Server-owned Round 2 Exam engine: state machine, timers, integrity, evaluation, and judge overrides."""

from __future__ import annotations

import os
import random
import tempfile
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from app.services.analyzer.fact_extractor import (
    FunctionFactProfile,
    extract_facts_from_python_source,
    extract_repository_facts,
)
from app.services.exam.coverage_matrix import (
    build_question_pool_and_matrix,
    classify_cell_status,
    compute_round1_decision,
    select_next_question,
)
from app.services.exam.models import (
    AnswerJobStatus,
    AnswerRecord,
    ExamQuestionRecord,
    ExamSessionRecord,
    ExamState,
    FactRecord,
    IntegrityIncident,
    Round1Decision,
    RoundConsistencyNote,
    SpeechCorrectionSuggestion,
    TrafficLight,
)
from app.services.exam.scorer import ExamEvaluationLLM, evaluate_exam_answer
from app.services.exam.store import SQLiteExamStore
from app.services.exam.transcription import (
    SpeechTranscriber,
    TranscriptionUnavailableError,
    apply_accepted_corrections,
    suggest_symbol_corrections,
)
from app.services.ingestion.repo_ingestor import IngestedFile, IngestedRepository
from app.services.viva.models import RepoAnalysisOutput

_TAB_LEAVE_TYPES = frozenset({"tab_switch", "fullscreen_exit", "blur"})
_FAIR_SCORING_RULE = "Your accent, grammar and pauses are not scored."
_REPORT_DISCLAIMER = "This report checks comprehension. It does not prove who wrote the code."

_TERM_HELPER_GLOSSARY: dict[str, str] = {
    "async": "Marks a function that can pause while waiting for I/O (network, disk) so other tasks can run.",
    "raise": "Stops normal execution and signals an error condition to the caller.",
    "except": "Catches and handles a raised error inside a try block so the program can recover.",
    "early_return": "Exits a function before reaching the end, usually after a guard check fails.",
    "check": "An `if` or loop condition that decides which branch of code runs next.",
    "signature": "The function's name, parameters, default values, and decorators.",
    "call": "Invokes another function or method to perform part of the work.",
    "ValueError": "A built-in Python error raised when an argument has the right type but an invalid value.",
    "None": "Python's null/empty value indicating no object or no value was supplied.",
}


class ExamDomainError(Exception):
    """HTTP-mapped domain error for Round 2 exam & judge APIs."""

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


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def build_rehearsed_demo_ingested_repo() -> IngestedRepository:
    """Small real Python repository run through the real AST analyzer and pipeline (Section 8)."""
    files = [
        IngestedFile(
            relative_path="shop/cart.py",
            size_bytes=260,
            line_count=18,
            content=(
                "# Rehearsed demo module\n"
                "\n"
                "def apply_discount(total: float, coupon) -> float:\n"
                "    return round(total * (1.0 - coupon.rate), 2)\n"
                "\n"
                "\n"
                "\n"
                "\n"
                "\n"
                "\n"
                "\n"
                "def checkout(cart, coupon=None):\n"
                "    if not cart:\n"
                "        raise ValueError(\"Cart is empty\")\n"
                "    total = sum(i.price * i.qty for i in cart)\n"
                "    if coupon and coupon.is_valid():\n"
                "        total = apply_discount(total, coupon)\n"
                "    return round(total, 2)\n"
            ),
        ),
        IngestedFile(
            relative_path="app/auth.py",
            size_bytes=210,
            line_count=9,
            content=(
                "def verify_token(token: str) -> dict:\n"
                "    if not token or not token.strip():\n"
                "        raise ValueError(\"Missing token\")\n"
                "    parts = token.split(\".\")\n"
                "    if len(parts) != 2:\n"
                "        return {\"valid\": False}\n"
                "    return {\"valid\": True, \"sub\": parts[0]}\n"
            ),
        ),
        IngestedFile(
            relative_path="app/orders.py",
            size_bytes=220,
            line_count=10,
            content=(
                "def create_order(payload: dict, repo) -> str:\n"
                "    if \"items\" not in payload or not payload[\"items\"]:\n"
                "        raise ValueError(\"Order must include items\")\n"
                "    try:\n"
                "        return repo.save(payload)\n"
                "    except RuntimeError:\n"
                "        raise ValueError(\"Could not persist order\")\n"
            ),
        ),
    ]
    return IngestedRepository(
        repo_url="https://github.com/vivavoce-demo/shop-orders",
        default_branch="main",
        files=files,
        skipped_files_count=0,
        skipped_oversized_count=0,
        warnings=["Using rehearsed Python demo repository run through the real AST & scoring pipeline."],
    )


def _compute_remaining_seconds(exam: ExamSessionRecord, now: datetime) -> tuple[int, int]:
    """Return `(total_remaining_seconds, round_remaining_seconds)` owned strictly by server."""
    if exam.round1_started_at is None:
        return exam.total_time_seconds, exam.round_time_seconds

    r1_elapsed = int(max(0.0, (now - exam.round1_started_at).total_seconds()))
    if exam.round2_started_at is not None:
        r1_used = min(exam.round_time_seconds, int(max(0.0, (exam.round2_started_at - exam.round1_started_at).total_seconds())))
        r2_elapsed = int(max(0.0, (now - exam.round2_started_at).total_seconds()))
        round_rem = max(0, exam.round_time_seconds - r2_elapsed)
        total_rem = max(0, exam.total_time_seconds - (r1_used + r2_elapsed))
        return total_rem, round_rem

    round_rem = max(0, exam.round_time_seconds - r1_elapsed)
    total_rem = max(0, exam.total_time_seconds - r1_elapsed)
    return total_rem, round_rem


def _validate_tab(exam: ExamSessionRecord, tab_id: str | None) -> None:
    if exam.active_tab_id and tab_id and exam.active_tab_id != tab_id:
        raise ExamDomainError(
            code="SESSION_ACTIVE_IN_ANOTHER_TAB",
            status_code=409,
            message="This exam session is already active in another browser tab or window.",
        )


def _tab_leave_count(exam: ExamSessionRecord) -> int:
    return sum(1 for inc in exam.incidents if inc.type in _TAB_LEAVE_TYPES)


def _integrity_warning_for_exam(exam: ExamSessionRecord) -> str | None:
    leaves = _tab_leave_count(exam)
    if leaves >= 5:
        return "Session paused after 5 leave incidents until the judge unlocks it."
    if leaves >= 3:
        return "Session flagged on the judge console (3+ leave incidents)."
    if leaves >= 1:
        return "You left the exam. This is recorded."
    return None


class ExamService:
    """Coordinates Round 2 exam lifecycle, integrity, scoring, audio cleanup, and judge actions."""

    def __init__(
        self,
        *,
        store: SQLiteExamStore,
        eval_llm: ExamEvaluationLLM | None = None,
        transcriber: SpeechTranscriber | None = None,
        retention_audio: bool = False,
        default_pass_mark: float = 6.0,
        default_total_seconds: int = 720,
        default_round_seconds: int = 360,
    ) -> None:
        self._store = store
        self._eval_llm = eval_llm
        self._transcriber = transcriber
        self._retention_audio = retention_audio
        self._default_pass_mark = default_pass_mark
        self._default_total_seconds = default_total_seconds
        self._default_round_seconds = default_round_seconds
        self._audio_dir = Path(tempfile.gettempdir()) / "vivavoce_audio"

    def create_exam(
        self,
        *,
        ingested: IngestedRepository,
        analysis: RepoAnalysisOutput,
        student_name: str = "Student",
        is_rehearsed_demo: bool = False,
        pass_mark: float | None = None,
        total_time_seconds: int | None = None,
        round_time_seconds: int | None = None,
        seed: int | None = None,
    ) -> ExamSessionRecord:
        now = _utc_now()
        profiles, vocab = extract_repository_facts(ingested)

        fact_records: list[FactRecord] = []
        facts_by_id: dict[str, FactRecord] = {}
        for prof in profiles.values():
            for f in prof.facts:
                rec = FactRecord(
                    fact_id=f.fact_id,
                    module=prof.file_path,
                    function=prof.function_name,
                    kind=f.kind.value,
                    value=f.value,
                    file=f.file_path,
                    start=f.start_line,
                    end=f.end_line,
                    sentence=f.sentence,
                )
                fact_records.append(rec)
                facts_by_id[rec.fact_id] = rec

        is_python_repo = "python" in [lang.lower() for lang in analysis.supported_languages] and bool(
            analysis.hotspots
        )
        chosen_seed = seed if seed is not None else random.SystemRandom().randint(1, 10_000_000)

        modules, cells, pool = build_question_pool_and_matrix(
            analysis=analysis,
            profiles_by_key=profiles,
            facts_by_id=facts_by_id,
            seed=chosen_seed,
        )

        if not pool and not is_python_repo:
            # Non-Python or empty-fact fallback: still disclose clearly (Section 3.2)
            warnings = [
                *analysis.warnings,
                "Fact-checking is not available for non-Python repositories; answers will be marked Needs human review.",
            ]
        else:
            warnings = list(analysis.warnings)

        if not pool:
            raise ExamDomainError(
                code="INSUFFICIENT_CODE_EVIDENCE",
                status_code=422,
                message="Repository lacks enough supported source functions to start an exam.",
                details={"warnings": warnings},
            )

        repo_name = "/".join(analysis.repo_url.rstrip("/").split("/")[-2:])
        exam = ExamSessionRecord(
            id=str(uuid4()),
            student=student_name.strip() or "Student",
            repo_url=analysis.repo_url,
            repo_name=repo_name,
            state=ExamState.READY,
            seed=chosen_seed,
            pass_mark=pass_mark if pass_mark is not None else self._default_pass_mark,
            total_time_seconds=total_time_seconds or self._default_total_seconds,
            round_time_seconds=round_time_seconds or self._default_round_seconds,
            is_python_repo=is_python_repo,
            is_rehearsed_demo=is_rehearsed_demo,
            files_read_count=len(ingested.files),
            functions_found_count=len(profiles),
            warnings=warnings,
            vocab_words=vocab,
            modules=modules,
            facts=fact_records,
            question_pool=pool,
            coverage_cells=cells,
            created_at=now,
            updated_at=now,
        )
        self._store.save(exam)
        return exam

    def get_exam(self, exam_id: str) -> ExamSessionRecord:
        exam = self._store.get(exam_id)
        if exam is None:
            raise ExamDomainError(
                code="EXAM_NOT_FOUND",
                status_code=404,
                message=f"Exam session {exam_id!r} was not found.",
            )
        return exam

    def _find_question(self, exam: ExamSessionRecord, question_id: str) -> ExamQuestionRecord | None:
        return next((q for q in exam.question_pool if q.question_id == question_id), None)

    def _build_profile_for_question(
        self,
        exam: ExamSessionRecord,
        q: ExamQuestionRecord,
    ) -> FunctionFactProfile | None:
        if not exam.is_python_repo:
            return None
        matching_facts = [
            f
            for f in exam.facts
            if f.file == q.file and f.function == q.function_name
        ]
        if not matching_facts:
            return None
        from app.services.analyzer.fact_extractor import CodeFact, FactKind

        code_facts = [
            CodeFact(
                fact_id=f.fact_id,
                module=f.module,
                file_path=f.file,
                function_name=f.function,
                kind=FactKind(f.kind),
                value=f.value,
                start_line=f.start,
                end_line=f.end,
                sentence=f.sentence,
            )
            for f in matching_facts
        ]
        return FunctionFactProfile(
            module=q.module,
            file_path=q.file,
            function_name=q.function_name,
            start_line=q.start,
            end_line=q.end,
            plain_english_summary=q.plain_english,
            facts=code_facts,
        )

    def give_consent_and_start_round1(
        self,
        exam_id: str,
        *,
        consent_accepted: bool,
        fullscreen_entered: bool,
        fullscreen_supported: bool = True,
        mic_tested: bool,
        tab_id: str,
    ) -> ExamSessionRecord:
        exam = self.get_exam(exam_id)
        if not consent_accepted:
            raise ExamDomainError(
                code="CONSENT_REQUIRED",
                status_code=400,
                message="Consent is required before starting the examination.",
            )
        if not fullscreen_entered and fullscreen_supported:
            raise ExamDomainError(
                code="FULLSCREEN_REQUIRED",
                status_code=400,
                message="Fullscreen mode must be entered from the start button before the exam begins.",
            )
        _validate_tab(exam, tab_id)

        if exam.state in {ExamState.ROUND1, ExamState.ROUND2} and exam.active_question_id:
            return exam

        now = _utc_now()
        exam.consent_accepted = True
        exam.mic_tested = mic_tested
        exam.active_tab_id = tab_id
        exam.last_heartbeat_at = now
        exam.round1_started_at = exam.round1_started_at or now
        exam.state = ExamState.ROUND1

        first_q = select_next_question(
            exam,
            round_number=1,
            round_remaining_seconds=exam.round_time_seconds,
        )
        if first_q is None:
            raise ExamDomainError(
                code="NO_QUESTIONS_AVAILABLE",
                status_code=422,
                message="No grounded questions could be selected for Round 1.",
            )

        # Update round number on pool copy
        exam.question_pool = [
            first_q if q.question_id == first_q.question_id else q
            for q in exam.question_pool
        ]
        exam.asked_question_ids.append(first_q.question_id)
        exam.active_question_id = first_q.question_id
        exam.active_question_started_at = now
        exam.updated_at = now
        self._store.save(exam)
        return exam

    def enter_round2(self, exam_id: str, *, tab_id: str | None = None) -> ExamSessionRecord:
        exam = self.get_exam(exam_id)
        _validate_tab(exam, tab_id)
        if exam.paused:
            raise ExamDomainError(
                code="EXAM_PAUSED",
                status_code=409,
                message="Exam is paused until the judge unlocks it.",
            )
        # Strict server-side Round 2 gate (Section 7.1 & 7.4 tests)
        if exam.state == ExamState.ROUND2 and exam.active_question_id:
            return exam
        if exam.round1_decision != Round1Decision.PASSED and not exam.judge_unlock_reason:
            raise ExamDomainError(
                code="ROUND2_LOCKED",
                status_code=403,
                message="Round 2 is locked until Round 1 is passed or unlocked by the judge.",
            )

        now = _utc_now()
        exam.round2_started_at = exam.round2_started_at or now
        exam.state = ExamState.ROUND2
        next_q = select_next_question(
            exam,
            round_number=2,
            round_remaining_seconds=exam.round_time_seconds,
        )
        if next_q is None:
            exam.state = ExamState.COMPLETE
            exam.active_question_id = None
        else:
            exam.question_pool = [
                next_q if q.question_id == next_q.question_id else q
                for q in exam.question_pool
            ]
            exam.asked_question_ids.append(next_q.question_id)
            exam.active_question_id = next_q.question_id
            exam.active_question_started_at = now
        exam.updated_at = now
        self._store.save(exam)
        return exam

    def request_hint(
        self,
        exam_id: str,
        *,
        question_id: str,
        tab_id: str | None = None,
    ) -> tuple[ExamSessionRecord, str, int]:
        exam = self.get_exam(exam_id)
        _validate_tab(exam, tab_id)
        if exam.active_question_id != question_id:
            raise ExamDomainError(
                code="INVALID_QUESTION_ID",
                status_code=409,
                message="Hints can only be requested for the active question.",
            )
        q = self._find_question(exam, question_id)
        if q is None:
            raise ExamDomainError(code="QUESTION_NOT_FOUND", status_code=404, message="Question not found.")

        # Track hints on existing pending answer or create/reuse a draft tracking dict in answers?
        # Store hints in an existing AnswerRecord if present, else track via a helper on judge_suggested_followups?
        # Cleaner: store pending hint count per question in AnswerRecord when submitted, or keep an active draft answer.
        draft = next((a for a in exam.answers if a.question_id == question_id), None)
        now = _utc_now()
        if draft is None:
            used = 0
            hint_text = q.hints[0]
            draft = AnswerRecord(
                answer_id=f"ans_{uuid4().hex[:10]}",
                question_id=question_id,
                round=q.round,
                mode="typed",
                raw_text="",
                final_text="",
                hints_used=1,
                revealed_hints=[hint_text],
                status=AnswerJobStatus.RECORDED,
                created_at=now,
            )
            exam.answers.append(draft)
            used = 1
        else:
            if draft.hints_used >= 2:
                raise ExamDomainError(
                    code="NO_MORE_HINTS",
                    status_code=409,
                    message="Both hints have already been used for this question.",
                )
            hint_text = q.hints[draft.hints_used]
            draft.hints_used += 1
            draft.revealed_hints.append(hint_text)
            used = draft.hints_used

        exam.updated_at = now
        self._store.save(exam)
        return exam, hint_text, used

    def _delete_audio_file_if_unretained(self, ans: AnswerRecord) -> None:
        if self._retention_audio:
            return
        if ans.score is not None and ans.score.light == TrafficLight.GREY:
            # Section 8: kept only while awaiting review
            return
        if ans.audio_path:
            try:
                Path(ans.audio_path).unlink(missing_ok=True)
                ans.audio_path = None
            except OSError:
                pass

    def _update_coverage_and_consistency(
        self,
        exam: ExamSessionRecord,
        question: ExamQuestionRecord,
        answer: AnswerRecord,
    ) -> None:
        status = classify_cell_status(answer)
        eff_score = (
            answer.score.judge_total
            if answer.score and answer.score.judge_total is not None
            else (answer.score.ai_total if answer.score else None)
        )
        for cell in exam.coverage_cells:
            if cell.module == question.module and cell.tier == question.tier:
                cell.status = status
                cell.score = eff_score
                cell.question_id = question.question_id
                break

        # Section 8: Round consistency check across Round 1 and Round 2 on same function
        if question.round == 2:
            r1_answers = [
                (a, self._find_question(exam, a.question_id))
                for a in exam.answers
                if a.round == 1 and a.claims
            ]
            for prev_ans, prev_q in r1_answers:
                if prev_q is None or prev_q.function_name != question.function_name or prev_q.file != question.file:
                    continue
                r1_sup = {c.quote for c in prev_ans.claims if c.verdict == "supported"}
                r1_con = {c.quote for c in prev_ans.claims if c.verdict == "contradicted"}
                r2_sup = {c.quote for c in answer.claims if c.verdict == "supported"}
                r2_con = {c.quote for c in answer.claims if c.verdict == "contradicted"}
                if (r1_sup and r2_con) or (r1_con and r2_sup):
                    r1_q = next(iter(r1_con or r1_sup))
                    r2_q = next(iter(r2_con or r2_sup))
                    exam.consistency_notes.append(
                        RoundConsistencyNote(
                            module=question.module,
                            function_name=question.function_name,
                            round1_quote=r1_q,
                            round2_quote=r2_q,
                            note=(
                                f"Conflicting claims on `{question.function_name}` between Round 1 and Round 2 "
                                "(context only; no automatic penalty)."
                            ),
                        )
                    )
                    break

    def _advance_exam_after_answer(self, exam: ExamSessionRecord, current_round: int) -> None:
        now = _utc_now()
        _, round_rem = _compute_remaining_seconds(exam, now)
        next_q = select_next_question(
            exam,
            round_number=current_round,
            round_remaining_seconds=round_rem,
        )
        if next_q is not None:
            exam.question_pool = [
                next_q if q.question_id == next_q.question_id else q
                for q in exam.question_pool
            ]
            exam.asked_question_ids.append(next_q.question_id)
            exam.active_question_id = next_q.question_id
            exam.active_question_started_at = now
            return

        exam.active_question_id = None
        exam.active_question_started_at = None
        if current_round == 1:
            decision = compute_round1_decision(exam.answers, pass_mark=exam.pass_mark)
            exam.round1_decision = decision
            if decision == Round1Decision.WAITING:
                exam.state = ExamState.WAITING_JUDGE
            elif decision == Round1Decision.NOT_PASSED:
                exam.state = ExamState.NOT_PASSED
            else:
                # Passed: remains in ROUND1 with active_question_id=None and round1_decision=PASSED
                # until student clicks Enter Round 2 (via enter_round2).
                exam.state = ExamState.ROUND1
        else:
            exam.state = ExamState.COMPLETE

    def submit_typed_answer(
        self,
        exam_id: str,
        *,
        question_id: str,
        answer_text: str,
        mode: str = "typed",
        tab_id: str | None = None,
    ) -> tuple[ExamSessionRecord, AnswerRecord]:
        exam = self.get_exam(exam_id)
        _validate_tab(exam, tab_id)
        if exam.paused:
            raise ExamDomainError(
                code="EXAM_PAUSED",
                status_code=409,
                message="Exam is paused until the judge unlocks it.",
            )
        if exam.state not in {ExamState.ROUND1, ExamState.ROUND2}:
            raise ExamDomainError(
                code="INVALID_EXAM_STATE",
                status_code=409,
                message=f"Cannot submit answers in state {exam.state.value!r}.",
            )
        if exam.active_question_id != question_id:
            raise ExamDomainError(
                code="INVALID_QUESTION_ID",
                status_code=409,
                message="Submitted question_id does not match the active question.",
            )

        q = self._find_question(exam, question_id)
        if q is None:
            raise ExamDomainError(code="QUESTION_NOT_FOUND", status_code=404, message="Question not found.")

        cleaned_text = answer_text.strip()
        if not cleaned_text:
            raise ExamDomainError(
                code="VALIDATION_ERROR",
                status_code=422,
                message="Answer text must not be empty.",
            )

        now = _utc_now()
        draft = next((a for a in exam.answers if a.question_id == question_id and a.raw_text == ""), None)
        hints_used = draft.hints_used if draft else 0
        revealed_hints = list(draft.revealed_hints) if draft else []
        if draft is not None:
            exam.answers = [a for a in exam.answers if a.answer_id != draft.answer_id]

        answer_id = draft.answer_id if draft else f"ans_{uuid4().hex[:10]}"
        ans = AnswerRecord(
            answer_id=answer_id,
            question_id=question_id,
            round=q.round,
            mode=mode,
            raw_text=cleaned_text,
            final_text=cleaned_text,
            stt_quality="typed" if mode == "typed" else "clear",
            hints_used=hints_used,
            revealed_hints=revealed_hints,
            status=AnswerJobStatus.CHECKING_CLAIMS,
            created_at=now,
        )

        profile = self._build_profile_for_question(exam, q)
        outcome = evaluate_exam_answer(
            answer_id=answer_id,
            transcript=cleaned_text,
            profile=profile,
            function_name=q.function_name,
            key_points=q.key_points,
            hints_used=hints_used,
            stt_quality=ans.stt_quality,
            is_python_repo=exam.is_python_repo,
            llm_client=self._eval_llm,
        )
        ans.claims = outcome.claims
        ans.score = outcome.score
        ans.status = outcome.status
        if outcome.suggested_followup:
            exam.judge_suggested_followups[question_id] = outcome.suggested_followup

        exam.answers.append(ans)
        exam.live_caption = ""
        self._update_coverage_and_consistency(exam, q, ans)
        self._advance_exam_after_answer(exam, q.round)
        exam.updated_at = _utc_now()
        self._store.save(exam)
        return exam, ans

    def submit_audio_answer(
        self,
        exam_id: str,
        *,
        question_id: str,
        audio_bytes: bytes,
        filename: str,
        content_type: str,
        tab_id: str | None = None,
    ) -> tuple[ExamSessionRecord, AnswerRecord]:
        exam = self.get_exam(exam_id)
        _validate_tab(exam, tab_id)
        if exam.paused:
            raise ExamDomainError(
                code="EXAM_PAUSED",
                status_code=409,
                message="Exam is paused until the judge unlocks it.",
            )
        if exam.active_question_id != question_id:
            raise ExamDomainError(
                code="INVALID_QUESTION_ID",
                status_code=409,
                message="Submitted question_id does not match the active question.",
            )
        q = self._find_question(exam, question_id)
        if q is None:
            raise ExamDomainError(code="QUESTION_NOT_FOUND", status_code=404, message="Question not found.")

        if self._transcriber is None:
            raise ExamDomainError(
                code="TRANSCRIPTION_UNAVAILABLE",
                status_code=503,
                message="Speech transcription is not configured; please submit a typed answer.",
            )

        self._audio_dir.mkdir(parents=True, exist_ok=True)
        safe_ext = ".webm" if "webm" in (content_type or "") else ".audio"
        audio_file = self._audio_dir / f"{exam_id}_{question_id}_{uuid4().hex[:8]}{safe_ext}"
        audio_file.write_bytes(audio_bytes)

        try:
            trans = self._transcriber.transcribe(
                audio_bytes=audio_bytes,
                filename=filename,
                content_type=content_type,
                vocab_words=exam.vocab_words,
            )
        except TranscriptionUnavailableError as exc:
            audio_file.unlink(missing_ok=True)
            raise ExamDomainError(
                code="TRANSCRIPTION_UNAVAILABLE",
                status_code=503,
                message=f"{exc} Please submit a typed answer instead.",
            ) from exc

        now = _utc_now()
        draft = next((a for a in exam.answers if a.question_id == question_id and a.raw_text == ""), None)
        hints_used = draft.hints_used if draft else 0
        revealed_hints = list(draft.revealed_hints) if draft else []
        if draft is not None:
            exam.answers = [a for a in exam.answers if a.answer_id != draft.answer_id]

        suggestions = suggest_symbol_corrections(trans.raw_text, exam.vocab_words)
        answer_id = draft.answer_id if draft else f"ans_{uuid4().hex[:10]}"
        ans = AnswerRecord(
            answer_id=answer_id,
            question_id=question_id,
            round=q.round,
            mode="voice",
            audio_path=str(audio_file),
            raw_text=trans.raw_text,
            final_text=trans.raw_text,
            stt_quality=trans.stt_quality,
            avg_logprob=trans.avg_logprob,
            no_speech_prob=trans.no_speech_prob,
            corrections=suggestions,
            hints_used=hints_used,
            revealed_hints=revealed_hints,
            status=AnswerJobStatus.CHECKING_CLAIMS,
            created_at=now,
        )

        # Evaluate immediately if no corrections are pending; otherwise evaluate raw_text now
        # and re-evaluate upon correction confirmation so state is always consistent.
        profile = self._build_profile_for_question(exam, q)
        outcome = evaluate_exam_answer(
            answer_id=answer_id,
            transcript=ans.final_text,
            profile=profile,
            function_name=q.function_name,
            key_points=q.key_points,
            hints_used=hints_used,
            stt_quality=ans.stt_quality,
            is_python_repo=exam.is_python_repo,
            llm_client=self._eval_llm,
        )
        ans.claims = outcome.claims
        ans.score = outcome.score
        ans.status = outcome.status
        if outcome.suggested_followup:
            exam.judge_suggested_followups[question_id] = outcome.suggested_followup

        exam.answers.append(ans)
        self._update_coverage_and_consistency(exam, q, ans)
        if not suggestions:
            self._delete_audio_file_if_unretained(ans)
            self._advance_exam_after_answer(exam, q.round)

        exam.updated_at = _utc_now()
        self._store.save(exam)
        return exam, ans

    def apply_speech_corrections(
        self,
        exam_id: str,
        *,
        answer_id: str,
        accepted_suggestion_ids: list[str],
        tab_id: str | None = None,
    ) -> tuple[ExamSessionRecord, AnswerRecord]:
        exam = self.get_exam(exam_id)
        _validate_tab(exam, tab_id)
        ans = next((a for a in exam.answers if a.answer_id == answer_id), None)
        if ans is None:
            raise ExamDomainError(code="ANSWER_NOT_FOUND", status_code=404, message="Answer not found.")
        q = self._find_question(exam, ans.question_id)
        if q is None:
            raise ExamDomainError(code="QUESTION_NOT_FOUND", status_code=404, message="Question not found.")

        final_text, updated_suggestions = apply_accepted_corrections(
            ans.raw_text,
            ans.corrections,
            set(accepted_suggestion_ids),
        )
        ans.final_text = final_text
        ans.corrections = updated_suggestions

        profile = self._build_profile_for_question(exam, q)
        outcome = evaluate_exam_answer(
            answer_id=ans.answer_id,
            transcript=ans.final_text,
            profile=profile,
            function_name=q.function_name,
            key_points=q.key_points,
            hints_used=ans.hints_used,
            stt_quality=ans.stt_quality,
            is_python_repo=exam.is_python_repo,
            llm_client=self._eval_llm,
        )
        ans.claims = outcome.claims
        ans.score = outcome.score
        ans.status = outcome.status
        if outcome.suggested_followup:
            exam.judge_suggested_followups[q.question_id] = outcome.suggested_followup

        self._delete_audio_file_if_unretained(ans)
        self._update_coverage_and_consistency(exam, q, ans)
        if exam.active_question_id == ans.question_id:
            self._advance_exam_after_answer(exam, q.round)

        exam.updated_at = _utc_now()
        self._store.save(exam)
        return exam, ans

    def record_incident(
        self,
        exam_id: str,
        *,
        incident_type: str,
        duration_seconds: int = 0,
        detail: str = "",
        tab_id: str | None = None,
    ) -> ExamSessionRecord:
        exam = self.get_exam(exam_id)
        _validate_tab(exam, tab_id)
        now = _utc_now()
        base_time = exam.round1_started_at or exam.created_at
        offset = int(max(0.0, (now - base_time).total_seconds()))

        exam.incidents.append(
            IntegrityIncident(
                incident_id=f"inc_{uuid4().hex[:10]}",
                session_id=exam.id,
                type=incident_type,
                start=now,
                offset_seconds=offset,
                duration_seconds=max(0, duration_seconds),
                detail=detail.strip(),
            )
        )
        if _tab_leave_count(exam) >= 5:
            exam.paused = True
            exam.pause_reason = "Paused after 5 leave incidents until the judge unlocks it."
        exam.updated_at = now
        self._store.save(exam)
        return exam

    def heartbeat(
        self,
        exam_id: str,
        *,
        tab_id: str,
        live_caption: str | None = None,
    ) -> ExamSessionRecord:
        exam = self.get_exam(exam_id)
        _validate_tab(exam, tab_id)
        now = _utc_now()
        if exam.active_tab_id is None:
            exam.active_tab_id = tab_id
        if exam.last_heartbeat_at is not None and exam.state in {ExamState.ROUND1, ExamState.ROUND2}:
            gap = int((now - exam.last_heartbeat_at).total_seconds())
            if gap > 15:
                base_time = exam.round1_started_at or exam.created_at
                offset = int(max(0.0, (now - base_time).total_seconds()))
                exam.incidents.append(
                    IntegrityIncident(
                        incident_id=f"inc_{uuid4().hex[:10]}",
                        session_id=exam.id,
                        type="heartbeat_gap",
                        start=now,
                        offset_seconds=offset,
                        duration_seconds=gap,
                        detail=f"Client heartbeat missed for {gap}s",
                    )
                )
        exam.last_heartbeat_at = now
        if live_caption is not None:
            exam.live_caption = live_caption[:500]
        exam.updated_at = now
        self._store.save(exam)
        return exam

    # ------------------------------------------------------------------
    # Judge actions (PIN-protected at route layer)
    # ------------------------------------------------------------------

    def judge_override_score(
        self,
        exam_id: str,
        *,
        answer_id: str,
        judge_total: float,
        judge_reason: str,
    ) -> ExamSessionRecord:
        exam = self.get_exam(exam_id)
        cleaned_reason = judge_reason.strip()
        if not cleaned_reason:
            raise ExamDomainError(
                code="OVERRIDE_REASON_REQUIRED",
                status_code=422,
                message="A written reason is required to override a score.",
            )
        ans = next((a for a in exam.answers if a.answer_id == answer_id), None)
        if ans is None or ans.score is None:
            raise ExamDomainError(code="ANSWER_NOT_FOUND", status_code=404, message="Scored answer not found.")

        ans.score.judge_total = max(0.0, min(10.0, round(judge_total * 2.0) / 2.0))
        ans.score.judge_reason = cleaned_reason
        if ans.status == AnswerJobStatus.NEEDS_REVIEW:
            ans.status = AnswerJobStatus.SCORED

        q = self._find_question(exam, ans.question_id)
        if q is not None:
            self._update_coverage_and_consistency(exam, q, ans)

        if exam.state == ExamState.WAITING_JUDGE:
            exam.round1_decision = compute_round1_decision(exam.answers, pass_mark=exam.pass_mark)
        exam.updated_at = _utc_now()
        self._store.save(exam)
        return exam

    def judge_unlock_round2(self, exam_id: str, *, reason: str) -> ExamSessionRecord:
        exam = self.get_exam(exam_id)
        cleaned = reason.strip()
        if not cleaned:
            raise ExamDomainError(
                code="UNLOCK_REASON_REQUIRED",
                status_code=422,
                message="A written reason is required to unlock Round 2.",
            )
        exam.judge_unlock_reason = cleaned
        exam.round1_decision = Round1Decision.PASSED
        exam.paused = False
        exam.pause_reason = None
        exam.updated_at = _utc_now()
        self._store.save(exam)
        return exam

    def judge_unpause(self, exam_id: str, *, reason: str = "") -> ExamSessionRecord:
        exam = self.get_exam(exam_id)
        exam.paused = False
        exam.pause_reason = None
        if reason.strip():
            now = _utc_now()
            base_time = exam.round1_started_at or exam.created_at
            exam.incidents.append(
                IntegrityIncident(
                    incident_id=f"inc_{uuid4().hex[:10]}",
                    session_id=exam.id,
                    type="judge_unpause",
                    start=now,
                    offset_seconds=int(max(0.0, (now - base_time).total_seconds())),
                    duration_seconds=0,
                    detail=reason.strip(),
                )
            )
        exam.updated_at = _utc_now()
        self._store.save(exam)
        return exam

    def judge_send_followup(
        self,
        exam_id: str,
        *,
        question_id: str,
        prompt: str,
    ) -> ExamSessionRecord:
        exam = self.get_exam(exam_id)
        cleaned = prompt.strip()
        if not cleaned:
            raise ExamDomainError(
                code="VALIDATION_ERROR",
                status_code=422,
                message="Follow-up prompt cannot be empty.",
            )
        parent_q = self._find_question(exam, question_id)
        if parent_q is None:
            raise ExamDomainError(code="QUESTION_NOT_FOUND", status_code=404, message="Parent question not found.")
        if any(q.is_followup and q.parent_question_id == question_id for q in exam.question_pool):
            raise ExamDomainError(
                code="FOLLOWUP_LIMIT_REACHED",
                status_code=409,
                message="At most one follow-up per question is permitted.",
            )

        fu_id = f"{question_id}_fu_1"
        fu_q = ExamQuestionRecord(
            question_id=fu_id,
            round=parent_q.round,
            module=parent_q.module,
            function_name=parent_q.function_name,
            tier=parent_q.tier,
            text=cleaned,
            plain_english=parent_q.plain_english,
            key_points=parent_q.key_points,
            good_answer=parent_q.good_answer,
            hints=parent_q.hints,
            file=parent_q.file,
            start=parent_q.start,
            end=parent_q.end,
            snippet=parent_q.snippet,
            is_followup=True,
            parent_question_id=question_id,
        )
        exam.question_pool.append(fu_q)
        exam.asked_question_ids.append(fu_id)
        exam.active_question_id = fu_id
        exam.active_question_started_at = _utc_now()
        exam.updated_at = _utc_now()
        self._store.save(exam)
        return exam

    def judge_finalize(self, exam_id: str) -> ExamSessionRecord:
        exam = self.get_exam(exam_id)
        exam.state = ExamState.FINALIZED
        exam.active_question_id = None
        for ans in exam.answers:
            if not self._retention_audio and ans.audio_path:
                try:
                    Path(ans.audio_path).unlink(missing_ok=True)
                    ans.audio_path = None
                except OSError:
                    pass
        exam.updated_at = _utc_now()
        self._store.save(exam)
        return exam

    # ------------------------------------------------------------------
    # Student-safe view & Judge view / Final Report serializers
    # ------------------------------------------------------------------

    def to_student_view(self, exam: ExamSessionRecord) -> dict[str, Any]:
        """Strictly strip key_points, good_answer, claims, verdicts, and numeric scores."""
        now = _utc_now()
        total_rem, round_rem = _compute_remaining_seconds(exam, now)
        active_q = (
            self._find_question(exam, exam.active_question_id)
            if exam.active_question_id
            else None
        )
        draft = (
            next((a for a in exam.answers if a.question_id == active_q.question_id and a.raw_text == ""), None)
            if active_q
            else None
        )
        active_payload = (
            {
                "question_id": active_q.question_id,
                "round": active_q.round,
                "module": active_q.module,
                "function_name": active_q.function_name,
                "tier": active_q.tier.value,
                "text": active_q.text,
                "file": active_q.file,
                "start": active_q.start,
                "end": active_q.end,
                "snippet": active_q.snippet,
                "is_followup": active_q.is_followup,
                "hints_used": draft.hints_used if draft else 0,
                "revealed_hints": list(draft.revealed_hints) if draft else [],
                "hints_remaining": 2 - (draft.hints_used if draft else 0),
            }
            if active_q is not None
            else None
        )

        # Round 1 gate status: student sees ONLY passed | not_passed | waiting (no scores!)
        round1_status: str | None = None
        if exam.round1_decision is not None:
            round1_status = exam.round1_decision.value

        return {
            "exam_id": exam.id,
            "student": exam.student,
            "repo_url": exam.repo_url,
            "repo_name": exam.repo_name,
            "state": exam.state.value,
            "paused": exam.paused,
            "pause_reason": exam.pause_reason,
            "is_python_repo": exam.is_python_repo,
            "is_rehearsed_demo": exam.is_rehearsed_demo,
            "files_read_count": exam.files_read_count,
            "functions_found_count": exam.functions_found_count,
            "facts_extracted_count": len(exam.facts),
            "warnings": exam.warnings,
            "modules": exam.modules,
            "total_time_seconds": exam.total_time_seconds,
            "round_time_seconds": exam.round_time_seconds,
            "total_remaining_seconds": total_rem,
            "round_remaining_seconds": round_rem,
            "round1_status": round1_status,
            "active_question": active_payload,
            "incident_count": len(exam.incidents),
            "leave_count": _tab_leave_count(exam),
            "integrity_warning": _integrity_warning_for_exam(exam),
            "fair_scoring_notice": _FAIR_SCORING_RULE,
            "fact_checking_available": exam.is_python_repo,
        }

    def to_judge_view(self, exam: ExamSessionRecord) -> dict[str, Any]:
        """Full live judge view including plain-English guides, term helpers, claims, and override controls."""
        now = _utc_now()
        total_rem, round_rem = _compute_remaining_seconds(exam, now)
        active_q = (
            self._find_question(exam, exam.active_question_id)
            if exam.active_question_id
            else None
        )

        # Build term helpers relevant to active question or session facts
        terms_present: list[dict[str, str]] = []
        seen_terms: set[str] = set()
        for f in exam.facts:
            if f.kind in _TERM_HELPER_GLOSSARY and f.kind not in seen_terms:
                seen_terms.add(f.kind)
                terms_present.append({"term": f.kind, "meaning": _TERM_HELPER_GLOSSARY[f.kind]})
            if f.kind == "raise":
                exc_t = str(f.value.get("type", ""))
                if exc_t in _TERM_HELPER_GLOSSARY and exc_t not in seen_terms:
                    seen_terms.add(exc_t)
                    terms_present.append({"term": exc_t, "meaning": _TERM_HELPER_GLOSSARY[exc_t]})

        answers_out: list[dict[str, Any]] = []
        for ans in exam.answers:
            if ans.raw_text == "" and ans.status == AnswerJobStatus.RECORDED:
                continue
            q = self._find_question(exam, ans.question_id)
            answers_out.append(
                {
                    "answer_id": ans.answer_id,
                    "question_id": ans.question_id,
                    "round": ans.round,
                    "module": q.module if q else "",
                    "function_name": q.function_name if q else "",
                    "question_text": q.text if q else "",
                    "file": q.file if q else "",
                    "start": q.start if q else 1,
                    "end": q.end if q else 1,
                    "snippet": q.snippet if q else "",
                    "mode": ans.mode,
                    "raw_text": ans.raw_text,
                    "final_text": ans.final_text,
                    "stt_quality": ans.stt_quality,
                    "hints_used": ans.hints_used,
                    "status": ans.status.value,
                    "claims": [c.model_dump() for c in ans.claims],
                    "score": ans.score.model_dump() if ans.score else None,
                    "suggested_followup": exam.judge_suggested_followups.get(ans.question_id),
                }
            )

        return {
            "exam_id": exam.id,
            "student": exam.student,
            "repo_url": exam.repo_url,
            "repo_name": exam.repo_name,
            "state": exam.state.value,
            "paused": exam.paused,
            "pause_reason": exam.pause_reason,
            "is_python_repo": exam.is_python_repo,
            "pass_mark": exam.pass_mark,
            "round1_decision": exam.round1_decision.value if exam.round1_decision else None,
            "judge_unlock_reason": exam.judge_unlock_reason,
            "total_remaining_seconds": total_rem,
            "round_remaining_seconds": round_rem,
            "live_caption": exam.live_caption,
            "active_question": (
                {
                    "question_id": active_q.question_id,
                    "round": active_q.round,
                    "module": active_q.module,
                    "function_name": active_q.function_name,
                    "tier": active_q.tier.value,
                    "text": active_q.text,
                    "plain_english": active_q.plain_english,
                    "good_answer": active_q.good_answer,
                    "key_points": [kp.model_dump() for kp in active_q.key_points],
                    "file": active_q.file,
                    "start": active_q.start,
                    "end": active_q.end,
                    "snippet": active_q.snippet,
                }
                if active_q
                else None
            ),
            "coverage_cells": [c.model_dump() for c in exam.coverage_cells],
            "answers": answers_out,
            "term_helpers": terms_present,
            "consistency_notes": [n.model_dump() for n in exam.consistency_notes],
            "integrity": {
                "incident_count": len(exam.incidents),
                "leave_count": _tab_leave_count(exam),
                "flagged": _tab_leave_count(exam) >= 3,
                "paused": exam.paused,
                "timeline": [
                    {
                        "incident_id": inc.incident_id,
                        "type": inc.type,
                        "offset_seconds": inc.offset_seconds,
                        "duration_seconds": inc.duration_seconds,
                        "detail": inc.detail,
                        "label": self._format_incident_line(inc),
                    }
                    for inc in exam.incidents
                ],
            },
        }

    def _format_incident_line(self, inc: IntegrityIncident) -> str:
        mm, ss = divmod(inc.offset_seconds, 60)
        ts = f"{mm:02d}:{ss:02d}"
        if inc.type in _TAB_LEAVE_TYPES:
            dur = f" for {inc.duration_seconds} seconds" if inc.duration_seconds else ""
            return f"{ts}, left the exam{dur}"
        if inc.type == "paste":
            return f"{ts}, paste attempted"
        if inc.type == "bulk_input":
            return f"{ts}, large text insertion ({inc.detail})"
        return f"{ts}, {inc.type.replace('_', ' ')}"

    def build_final_report(self, exam: ExamSessionRecord) -> dict[str, Any]:
        """Build Section 9 final report with coverage summary, claim tables, overrides, and timeline."""
        examined_modules = {
            c.module for c in exam.coverage_cells if c.status != c.status.NOT_ASKED
        }
        judge_view = self.to_judge_view(exam)
        return {
            "exam_id": exam.id,
            "student": exam.student,
            "repo_url": exam.repo_url,
            "repo_name": exam.repo_name,
            "state": exam.state.value,
            "is_python_repo": exam.is_python_repo,
            "round1_decision": exam.round1_decision.value if exam.round1_decision else None,
            "judge_unlock_reason": exam.judge_unlock_reason,
            "coverage_summary": f"{len(examined_modules)} of {len(exam.modules)} hotspots examined",
            "coverage_cells": judge_view["coverage_cells"],
            "questions": judge_view["answers"],
            "consistency_notes": judge_view["consistency_notes"],
            "integrity_heading": "Context, not proof",
            "integrity_timeline": judge_view["integrity"]["timeline"],
            "fair_scoring_notice": _FAIR_SCORING_RULE,
            "disclaimer": _REPORT_DISCLAIMER,
        }
