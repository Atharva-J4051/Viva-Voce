# Atharva Viva Evaluation Module — Integration Guide

> **Branch:** `feat/atharva-viva-evaluation`
> **Scope:** `backend/app/services/viva/` (111 passing tests across `backend/tests/`)
> **Source Contract:** `docs/API_CONTRACT.md` (`DRAFT`)
> **Note:** All symbol names, signatures, and field names below are derived directly from the implemented files in `backend/app/services/viva/`. Unresolved team decisions are explicitly marked as **[UNRESOLVED DECISION]**.

---

## 1. Exact Input Expected from Repository Analysis

Atharva's module consumes a `RepoAnalysisOutput` Pydantic v2 model (`backend/app/services/viva/models.py`). Every model uses `StrictModel` (`extra="forbid"`, `str_strip_whitespace=True`) and Pydantic `StrictInt` (rejects booleans and numeric strings such as `"3"`).

### `RepoAnalysisOutput` Fields

| Field | Type | Default | Validation / Constraint |
| :--- | :--- | :--- | :--- |
| `repo_url` | `str` | Required | Must be `https://github.com/<owner>/<repo>` (no query, fragment, credentials, or `.` / `..` segments; trailing `/` normalized). |
| `default_branch` | `str \| None` | `None` | Optional branch name. |
| `supported_languages` | `list[str]` | `[]` | Languages actually parsed and supported. |
| `unsupported_files_count` | `StrictInt` | `0` | Must be integer `>= 0`. |
| `warnings` | `list[str]` | `[]` | Honest analysis limitations/skipped-file notes. |
| `hotspots` | `list[CodeHotspot]` | `[]` | Ranked code units. At least **3 unique valid hotspots** are required for a grounded MVP viva (`min_questions=3`). |

### `CodeHotspot` Fields

| Field | Type | Default | Validation / Constraint |
| :--- | :--- | :--- | :--- |
| `hotspot_id` | `str` | Required | Non-empty; must be unique across `hotspots` for grounding validation to accept it. |
| `file_path` | `str` | Required | Safe relative path (no leading `/` or `\`, no `..` / `.` / empty segments, no drive prefix `:`, no `\x00`). |
| `language` | `str` | Required | Non-empty language name (e.g., `"python"`). |
| `symbol_name` | `str` | Required | Non-empty extracted function, method, or class name. |
| `symbol_type` | `SymbolType` | Required | `"function"` \| `"method"` \| `"class"` \| `"module_block"`. |
| `signature` | `str \| None` | `None` | Optional extracted signature. |
| `start_line` | `StrictInt` | Required | Integer `>= 1`. |
| `end_line` | `StrictInt` | Required | Integer `>= start_line` and `<= line_count`. |
| `snippet` | `str` | Required | Non-empty source text from the extracted range. |
| `line_count` | `StrictInt` | Required | Total lines in `file_path` (`>= 1`). |
| `hotspot_score` | `float` | Required | `0.0 <= hotspot_score <= 1.0`. |
| `hotspot_reasons` | `list[str]` | `[]` | Evidence-backed reasons why this unit was selected. |
| `suggested_tiers` | `list[CognitiveTier]` | `[]` | Subset of `"code_walkthrough"`, `"design_rationale"`, `"edge_case"`, `"modification_challenge"`. |
| `dependencies` | `list[str]` | `[]` | Referenced symbols visible in the snippet. |

---

## 2. How `RepoAnalysisOutput` Is Validated

Validation happens in three layers across `models.py`, `evidence_validator.py`, and `question_planner.py`:

1. **Schema Validation (`models.py`):**
   - `RepoAnalysisOutput` and `CodeHotspot` reject extra fields, malformed GitHub URLs, unsafe paths, boolean/string integers, and invalid line bounds (`end_line < start_line` or `end_line > line_count`).
2. **Hotspot Deduplication & Sufficiency (`question_planner._collect_valid_hotspots`):**
   - Any `hotspot_id` appearing more than once in `analysis.hotspots` is treated as ambiguous and excluded.
   - Remaining unique hotspots are sorted by `hotspot_score` descending.
   - If fewer than `min_questions` (default `3`) unique hotspots exist, `plan_viva_questions` returns `sufficient_evidence=False` without calling the LLM or inventing questions.
3. **Server-Side Evidence Grounding (`evidence_validator.py`):**
   - `validate_code_evidence(evidence, analysis, *, expected_repo_url=None) -> EvidenceValidationResult`
   - `ensure_valid_code_evidence(evidence, analysis, *, expected_repo_url=None) -> CodeEvidence` (raises `EvidenceValidationError`)
   - Verifies:
     1. `analysis.repo_url` matches `expected_repo_url` (when provided).
     2. `evidence` passes `CodeEvidence.model_validate(...)` (including `extra="forbid"`, path safety, and `1 <= start_line <= end_line`).
     3. `evidence.hotspot_id` uniquely matches one `CodeHotspot` in `analysis.hotspots`.
     4. `evidence.file_path == hotspot.file_path` and `evidence.symbol_name == hotspot.symbol_name`.
     5. `hotspot.start_line <= evidence.start_line` and `evidence.end_line <= hotspot.end_line`.
     6. `evidence.snippet` is grounded in `hotspot.snippet`: exact line-slice match when `len(hotspot.snippet.splitlines()) == (hotspot.end_line - hotspot.start_line + 1)`, or contiguous normalized line-subsequence match otherwise. Invalid evidence is rejected, never silently repaired.

---

## 3. How the Question Planner Generates Grounded Questions

Entry point: `plan_viva_questions` (`backend/app/services/viva/question_planner.py`):

```python
def plan_viva_questions(
    analysis: RepoAnalysisOutput,
    *,
    llm_client: QuestionPlannerLLM | None = None,
    min_questions: int = 3,
    max_questions: int = 4,
) -> QuestionPlanResult
```

- **Sufficiency check:** If `< min_questions` unique valid hotspots exist, returns `QuestionPlanResult(sufficient_evidence=False, questions=[], insufficient_evidence_reason=..., warnings=...)`.
- **LLM path (`llm_client` provided):**
  - Calls `llm_client.generate_questions(repo_url=..., hotspots=..., target_count=min(max_questions, len(valid_hotspots)), allowed_tiers=..., previous_errors=...)`.
  - Parses JSON/mapping strictly via `LLMQuestionPlanPayload` (`extra="forbid"`, rejecting hidden chain-of-thought).
  - Validates every draft question through `validate_code_evidence`, drops duplicate prompts, drops repeated `(hotspot_id, cognitive_tier)` pairs, requires non-empty `expected_concepts`, and requires at least `min_questions` distinct hotspots across the plan.
  - Retries **at most once** (`llm_attempts <= 2`) if parsing, schema, grounding, or count checks fail.
- **Deterministic fallback:**
  - Runs when `llm_client is None` or when both LLM attempts fail (`used_fallback=True`).
  - Assigns distinct hotspots to distinct cognitive tiers (`code_walkthrough`, `design_rationale`, `edge_case`, `modification_challenge`), honoring `hotspot.suggested_tiers` first, builds grounded prompts and `expected_concepts` without authorship claims, and validates every `CodeEvidence` with `ensure_valid_code_evidence`.
- **Sequential IDs:** Output `VivaQuestion` items always receive sequential `question_id` (`"q_1"`, `"q_2"`, ...) and matching `order` (`1`, `2`, ...).

---

## 4. How the Session Engine Handles Answers and Follow-Ups

State machine (`VivaSessionEngine` in `backend/app/services/viva/session_engine.py`):

```text
created ─▶ in_progress ◀──(follow-up answered, more questions)── awaiting_followup
   │            │                                                       │
   │            └──(last main sufficient/incorrect/not_assessable)──────┼─▶ completed
   ├─▶ insufficient_evidence (< min_questions valid hotspots)           │
   └─▶ failed (unexpected planning error or mark_failed)                │
```

1. **Session creation (`create_session`):**
   - Persists an initial `SessionStatus.CREATED` session in `SessionStore` along with `RepoAnalysisOutput`.
   - Calls `plan_viva_questions`: transitions to `IN_PROGRESS` (`current_question_index=0`, `questions=plan.questions`), `INSUFFICIENT_EVIDENCE` (`questions=[]`), or `FAILED` if planning raises unexpectedly.
2. **Answer submission validation (`submit_answer` -> `_parse_submission`):**
   - Missing `session_id` -> `SessionNotFoundError` (`404`, `SESSION_NOT_FOUND`).
   - Non-active status (`completed`, `insufficient_evidence`, `failed`, `created`) -> `InvalidSessionStateError` (`409`, `INVALID_SESSION_STATE`).
   - Empty/whitespace or oversized (`> 5000` chars) `answer_text` or malformed payload -> `AnswerValidationError` (`422`, `VALIDATION_ERROR`).
   - Wrong `answer_type` or wrong `question_id` for the current state (including passing parent `"q_1"` or `"q_1_fu_2"` instead of `"q_1_fu_1"` while `awaiting_followup`) -> `InvalidSessionStateError` (`409`, `INVALID_SESSION_STATE`).
   - Duplicate main or follow-up answer for the active turn -> `InvalidSessionStateError` (`409`, `INVALID_SESSION_STATE`).
3. **Main answer progression (`_handle_main_answer`):**
   - Calls `evaluate_main_answer(...)`.
   - `_enforce_mandatory_followup` guarantees that `incomplete`, `vague`, or `inconsistent` main answers **always** trigger 1 follow-up (synthesizing a grounded prompt from `question.evidence` and `missing_or_inconsistent_points` if the LLM returned `needs_followup=False`), while preserving the original `assessment_label`, `comprehension_summary`, `matched_concepts`, and `missing_or_inconsistent_points`.
   - Calls `create_followup_question(active_question, evaluation)` -> creates `FollowUpQuestion` with ID `f"{question.question_id}_fu_1"` grounded in `active_question.evidence`, saves `QuestionTurn`, sets `status = AWAITING_FOLLOWUP`, and keeps `current_question_index` unchanged.
   - Main answers labelled `sufficient`, `incorrect`, or `not_assessable` skip follow-ups and advance immediately (`_advance_or_complete`).
4. **Follow-up answer progression (`_handle_followup_answer`):**
   - Calls `evaluate_followup_answer(...)` (which enforces `turn_type="followup"`, `needs_followup=False`, `followup_prompt=None`).
   - Updates the active `QuestionTurn` with `followup_answer`, `followup_input_mode`, and `followup_evaluation`, and calls `_advance_or_complete`. A second follow-up is impossible.
5. **Completion & transcript preservation (`_advance_or_complete`, `build_transcript`):**
   - Advances `current_question_index` if more questions remain (`status = IN_PROGRESS`).
   - On the final turn (after any triggered follow-up), builds ordered `TranscriptEntry` records via `build_transcript`, invokes `report_builder.build_report(...)`, and transitions to `SessionStatus.COMPLETED` with `report` populated.
   - If `VivaSessionEngine(report_builder=None)` was explicitly constructed with `None`, finalizing raises `SessionEngineError(code="REPORT_BUILDER_NOT_CONFIGURED", status_code=500)`.

---

## 5. How Answer Evaluation and Report Generation Work

### Answer Evaluation (`backend/app/services/viva/evaluator.py`)
- `evaluate_main_answer(question, answer_text, *, llm_client=None, analysis=None) -> AnswerEvaluation`
- `create_followup_question(question, evaluation, *, existing_followup=None) -> FollowUpQuestion | None`
- `evaluate_followup_answer(question, main_answer, followup_question, followup_answer, *, llm_client=None, analysis=None) -> AnswerEvaluation`
- Validates LLM output strictly against `AnswerEvaluation` (`extra="forbid"`, checking `turn_type`, allowed follow-up trigger labels, and no follow-up on `followup` turns), retrying at most once.
- When `llm_client is None` or both attempts fail, falls back conservatively to `assessment_label="not_assessable"`, `needs_followup=False`, `followup_prompt=None` without keyword-only grading or unsupported code claims.

### Final Report Generation (`backend/app/services/viva/report_builder.py`)
- `build_viva_report(*, session_id, repo_url, questions, turns, transcript=None, analysis_warnings=None, llm_client=None) -> VivaReport`
- `VivaReportBuilder(llm_client=None).build_report(...) -> VivaReport`
- **Completeness guard:** Rejects empty questions, mismatched turn counts, missing main answers/evaluations, or unanswered follow-ups.
- **LLM validation (1 retry):** Validates `LLMReportAssessmentPayload` (`extra="forbid"`), requires all 4 unique `RubricDimension` entries (`conceptual_clarity`, `architectural_reasoning`, `code_comprehension`, `edge_case_awareness`), verifies every `transcript_refs` entry exists in the session, rejects prohibited cheating/plagiarism/authorship claims, and checks every `code_evidence` item is contained inside an exact verified `(file_path, symbol_name, start_line, end_line)` interval (never merging disjoint intervals).
- **Conservative deterministic fallback:** Maps cognitive tiers to rubric dimensions, averages assessable turn outcomes (`1–4`), sets `score=0` and `insufficient_evidence=True` when no relevant question or assessable answer exists for a dimension, and attaches `analysis_warnings`, standard honest limitations, and `human_review_note`.

---

## 6. Exact Public Interfaces for Aryan's FastAPI Routes

Aryan's FastAPI layer should instantiate and hold a shared `VivaSessionEngine` (defaulting to `InMemorySessionStore()` and `VivaReportBuilder()` unless custom implementations are injected):

```python
from app.services.viva.session_engine import (
    AnswerValidationError,
    InMemorySessionStore,
    InvalidSessionStateError,
    ReportNotReadyError,
    SessionEngineError,
    SessionNotFoundError,
    SubmitAnswerOutcome,
    VivaSessionEngine,
)
```

### Engine Construction
```python
engine = VivaSessionEngine(
    store=...,           # optional SessionStore (defaults to InMemorySessionStore())
    question_llm=...,    # optional QuestionPlannerLLM (defaults to None -> deterministic)
    evaluator_llm=...,   # optional AnswerEvaluatorLLM (defaults to None -> conservative fallback)
    report_builder=...,  # optional ReportBuilder (defaults to VivaReportBuilder())
)
```

### Public Methods on `VivaSessionEngine`

| Method | Signature | Returns | Raises / Notes |
| :--- | :--- | :--- | :--- |
| `create_session` | `create_session(analysis: RepoAnalysisOutput, *, session_id: str \| None = None, min_questions: int = 3, max_questions: int = 4) -> VivaSession` | `VivaSession` | Check `session.status` (`IN_PROGRESS`, `INSUFFICIENT_EVIDENCE`, or `FAILED`). |
| `get_session` | `get_session(session_id: str) -> VivaSession` | `VivaSession` | `SessionNotFoundError` (`404`) |
| `get_active_prompt` | `get_active_prompt(session_id: str) -> VivaQuestion \| FollowUpQuestion \| None` | `VivaQuestion \| FollowUpQuestion \| None` | `SessionNotFoundError` (`404`); returns `None` when not `in_progress`/`awaiting_followup`. |
| `submit_answer` | `submit_answer(session_id: str, submission: SubmitAnswerRequest \| Mapping[str, Any]) -> SubmitAnswerOutcome` | `SubmitAnswerOutcome` | `SessionNotFoundError` (`404`), `InvalidSessionStateError` (`409`), `AnswerValidationError` (`422`), `SessionEngineError` (`500` if `report_builder=None` explicitly). |
| `get_transcript` | `get_transcript(session_id: str) -> list[TranscriptEntry]` | `list[TranscriptEntry]` | `SessionNotFoundError` (`404`) |
| `get_report` | `get_report(session_id: str) -> VivaReport` | `VivaReport` | `SessionNotFoundError` (`404`), `ReportNotReadyError` (`409`) |
| `mark_failed` | `mark_failed(session_id: str, reason: str \| None = None) -> VivaSession` | `VivaSession` | `SessionNotFoundError` (`404`), `InvalidSessionStateError` (`409` if already `completed`) |

Every `SessionEngineError` exposes `.status_code`, `.code`, `.message`, and `.details` matching the `ErrorResponse` envelope in `docs/API_CONTRACT.md` Section 9.

---

## 7. Exact Response DTO Requirements (`VivaQuestion | FollowUpQuestion | None` and `SubmitAnswerOutcome`)

Atharva's service returns **domain models**, whereas `docs/API_CONTRACT.md` Section 8 specifies **public HTTP DTO shapes**. Aryan's FastAPI route layer (or an agreed serializer) must transform the domain objects as follows:

### Case A: Serializing `active_question` (`get_active_prompt` -> `VivaQuestion | FollowUpQuestion | None`)
- **If `None`** (`status` is `"completed"`, `"insufficient_evidence"`, or `"failed"`):
  - Set `"active_question": null`.
- **If `VivaQuestion`** (`status == "in_progress"`):
  - **Strip `expected_concepts`** so the student never receives the answer key.
  - Emit:
    - `question_id`: `q.question_id`
    - `order`: `q.order`
    - `turn_type`: `"main"`
    - `cognitive_tier`: `q.cognitive_tier.value`
    - `prompt`: `q.prompt`
    - `evidence`: `q.evidence`
- **If `FollowUpQuestion`** (`status == "awaiting_followup"`):
  - `FollowUpQuestion` does **not** carry `order` or `cognitive_tier`; obtain both from `parent_q = session.questions[session.current_question_index]`.
  - Emit:
    - `question_id`: `fu.followup_id` (e.g., `"q_1_fu_1"`)
    - `parent_question_id`: `fu.parent_question_id`
    - `order`: `parent_q.order`
    - `turn_type`: `"followup"`
    - `cognitive_tier`: `parent_q.cognitive_tier.value`
    - `prompt`: `fu.prompt`
    - `evidence`: `fu.evidence`

### Case B: Serializing `SubmitAnswerOutcome` (`POST /api/v1/sessions/{session_id}/answers`)
`SubmitAnswerOutcome` contains:
- `session: VivaSession`
- `evaluation: AnswerEvaluation`
- `next_main_question: VivaQuestion | None`
- `next_followup: FollowUpQuestion | None`

Map to Section 8.3 response fields:
- `session_id`: `outcome.session.session_id`
- `status`: `outcome.session.status.value`
- `current_question_index`: `outcome.session.current_question_index`
- `total_questions`: `len(outcome.session.questions)`
- `last_evaluation`: `AnswerEvaluation` does **not** carry `question_id`; attach the submitted `question_id` alongside:
  - `question_id`: submitted `question_id` (`"q_1"` or `"q_1_fu_1"`)
  - `turn_type`: `outcome.evaluation.turn_type.value`
  - `assessment_label`: `outcome.evaluation.assessment_label.value`
  - `comprehension_summary`: `outcome.evaluation.comprehension_summary`
  - *(Section 8.3 omits internal `matched_concepts`, `missing_or_inconsistent_points`, `needs_followup`, and `followup_prompt` from `last_evaluation`.)*
- `next_question`:
  - If `outcome.next_followup is not None`: serialize using the `FollowUpQuestion` rules above (getting `order` and `cognitive_tier` from `outcome.session.questions[outcome.session.current_question_index]`).
  - Else if `outcome.next_main_question is not None`: serialize using the `VivaQuestion` rules above (omitting `expected_concepts`).
  - Else (`status == "completed"`): `null`.

### Case C: `GET /api/v1/sessions/{session_id}/report`
- `engine.get_report(session_id)` returns `VivaReport` directly, which already matches the Section 8.4 JSON schema.

---

## 8. How Krishna's Code-Analysis Output Maps to Atharva's Models

Krishna's parser/ranker should construct `RepoAnalysisOutput` (or a matching `dict` validated via `RepoAnalysisOutput.model_validate(...)`) as follows:

| Krishna Analyzer Output | Target Model Field | Requirements / Pitfalls |
| :--- | :--- | :--- |
| Validated GitHub URL | `RepoAnalysisOutput.repo_url` | Must be `https://github.com/<owner>/<repo>` with no `.git`? *(Note: `owner/repo.git` passes `_GITHUB_SEGMENT_RE`, while query/fragment/credentials fail.)* |
| Inspected branch | `RepoAnalysisOutput.default_branch` | String or `None`. |
| Parsed languages | `RepoAnalysisOutput.supported_languages` | Only languages actually parsed and tested (e.g., `["python"]`). |
| Skipped file count | `RepoAnalysisOutput.unsupported_files_count` | Must be integer `>= 0` (not `bool` or `str`). |
| Parser limitations/notes | `RepoAnalysisOutput.warnings` | Plain-language notes surfaced into `VivaSession` and `VivaReport.limitations`. |
| Extracted code unit ID | `CodeHotspot.hotspot_id` | Must be non-empty and **unique** across `hotspots` (duplicates are dropped). |
| Repo-relative file path | `CodeHotspot.file_path` | Forward-slash relative path (no leading `/`, no `./`, no `..`). |
| Symbol name & kind | `CodeHotspot.symbol_name`, `symbol_type`, `signature` | `symbol_type` must be one of `SymbolType`; `signature` optional. |
| Line span & total file lines | `CodeHotspot.start_line`, `end_line`, `line_count` | Real 1-based integers with `1 <= start_line <= end_line <= line_count`. |
| Extracted source lines | `CodeHotspot.snippet` | Exact source lines for `start_line..end_line`. Keeping `len(snippet.splitlines()) == end_line - start_line + 1` enables strict line-offset sub-range validation. |
| Ranker score & reasons | `CodeHotspot.hotspot_score`, `hotspot_reasons` | Float in `[0.0, 1.0]`; reasons must reflect actual visible code. |
| Recommended tiers | `CodeHotspot.suggested_tiers` | List of `CognitiveTier` strings (`code_walkthrough`, `design_rationale`, `edge_case`, `modification_challenge`). |
| Direct dependencies | `CodeHotspot.dependencies` | List of symbol names visible in the snippet. |

**Minimum MVP Requirement:** Supply at least **3 unique valid `CodeHotspot` items** when the repository has sufficient supported code; otherwise return fewer hotspots with explanatory `warnings` so `VivaSessionEngine` discloses `insufficient_evidence`.

---

## 9. Implementation Status, Mocked Boundaries, and Unresolved Decisions

### Already Implemented & Verified (`backend/app/services/viva/` + `backend/tests/`)
- `models.py` + `test_models.py` (38 tests): Strict Pydantic v2 models for the viva domain.
- `evidence_validator.py` + `test_evidence_validator.py` (22 tests): Server-side code grounding validation.
- `question_planner.py` + `test_question_planner.py` (12 tests): Grounded question planning, 1-retry, deterministic fallback, and insufficient-evidence disclosure.
- `evaluator.py` + `test_evaluator.py` (11 tests): Main and follow-up evaluation, max-1 follow-up enforcement, 1-retry, and conservative fallback.
- `session_engine.py` + `test_session_engine.py` (13 tests): Session lifecycle, state/ID validation, mandatory follow-ups on `incomplete`/`vague`/`inconsistent`, transcript preservation.
- `report_builder.py` + `test_report_builder.py` (10 tests): 4-dimension `0–4` rubric report builder, exact interval validation, prohibited-claim filtering, and fallback.
- `test_viva_end_to_end.py` (5 tests): Full pipeline integration tests (**111 total passing tests**).

### Currently Mocked / Offline-Fallback
- **LLM providers:** `QuestionPlannerLLM`, `AnswerEvaluatorLLM`, and `ReportLLM` are tested with deterministic stubs (`StubQuestionPlannerLLM`, `StubEvaluatorLLM`, `StubReportLLM`). When `None`, the engine runs offline using deterministic question templates, conservative `not_assessable` evaluations, and deterministic tier-averaged reports.
- **Repository analysis inputs:** Fixture `RepoAnalysisOutput` objects are used in tests instead of Krishna's real parser.
- **Persistence:** `InMemorySessionStore` holds sessions in process memory.

### Remaining Unintegrated Work (Outside Atharva's Core Module)
- Aryan's FastAPI application, endpoints (`/api/v1/health`, `/api/v1/sessions`, `/api/v1/sessions/{session_id}`, `/api/v1/sessions/{session_id}/answers`, `/api/v1/sessions/{session_id}/report`), `ErrorResponse` exception handlers, HTTP response DTO serialization, and safe public GitHub repo cloning/filtering.
- Krishna's AST/static source parser, hotspot ranker, and `RepoAnalysisOutput` builder.
- Real LLM provider adapter(s) implementing `QuestionPlannerLLM`, `AnswerEvaluatorLLM`, and `ReportLLM`, plus `.env.example` and environment-variable config.
- Akshara's frontend examination workspace and report view.
- Dependency manifest (`requirements.txt` / `pyproject.toml`) including `fastapi`, `uvicorn`, `pydantic`, `pytest`, and chosen LLM SDK.

### Unresolved Integration Decisions (**[UNRESOLVED DECISION]**)
1. **[UNRESOLVED DECISION] Handling `SessionStatus.INSUFFICIENT_EVIDENCE` in `POST /api/v1/sessions`:**
   `VivaSessionEngine.create_session` returns a `VivaSession` with `status="insufficient_evidence"`, whereas `docs/API_CONTRACT.md` Section 9 lists `422 INSUFFICIENT_CODE_EVIDENCE`. Aryan and Akshara must decide whether `POST /api/v1/sessions` returns HTTP `422` `ErrorResponse` or HTTP `201`/`200` with `status: "insufficient_evidence"`.
2. **[UNRESOLVED DECISION] DTO Serializer Ownership:**
   Who owns the mapping layer that strips `expected_concepts` from `VivaQuestion`, adds `order`/`cognitive_tier` to `FollowUpQuestion`, and attaches `question_id` to `last_evaluation` (Aryan in FastAPI route schemas vs. a shared adapter in `app/services/viva/`)?
3. **[UNRESOLVED DECISION] LLM Provider, SDK, and Environment Variables:**
   Which LLM provider and model will back `QuestionPlannerLLM`, `AnswerEvaluatorLLM`, and `ReportLLM`, and what `.env.example` variable names will be used?
4. **[UNRESOLVED DECISION] Repository Layout & Packaging:**
   `backend/` currently holds `app/services/viva/` and `tests/`, while `requirements.txt` / `pyproject.toml`, `.gitignore`, `.env.example`, and `frontend/` paths are not yet finalized across all 4 branches.
5. **[UNRESOLVED DECISION] Session Persistence & Sync/Async Ingestion (`API_CONTRACT.md` Section 10):**
   Confirm `InMemorySessionStore` vs. SQLite/JSON persistence, synchronous `POST /api/v1/sessions` timeout budget, and CORS/port conventions (`8000` / `3000`).
6. **[UNRESOLVED DECISION] Supported MVP Languages & Full-File vs. Snippet Viewer (`API_CONTRACT.md` Section 10):**
   Confirm Krishna's officially supported MVP language(s) and whether `evidence.snippet` is sufficient for Akshara's code viewer.

---

## 10. Suggested End-to-End Integration Sequence

1. **Team Contract & Layout Sign-Off:** Resolve the **[UNRESOLVED DECISION]** items above (especially HTTP `422` vs `insufficient_evidence`, FastAPI DTO mapping, ports/CORS, and `.env.example` key names) and merge `docs/API_CONTRACT.md` + `docs/CONTEXT.md` to `main`.
2. **Merge Atharva's Viva Engine (`feat/atharva-viva-evaluation`):** Land `backend/app/services/viva/` and its 111 passing tests onto `main` so Aryan and Krishna can import `RepoAnalysisOutput`, `VivaSessionEngine`, and the `SessionEngineError` classes directly.
3. **Wire Aryan's FastAPI Skeleton + DTOs (with Mock Analyzer):** Expose the 5 `/api/v1` endpoints, register `SessionEngineError` -> `ErrorResponse` exception handlers, and implement the Section 8 response DTO mapping (stripping `expected_concepts`, enriching `FollowUpQuestion` with `order`/`cognitive_tier`, attaching `question_id` to `last_evaluation`). Test HTTP routes end-to-end with a stub `RepoAnalysisOutput` and deterministic engine.
4. **Connect Krishna's Code Analyzer:** Plug Krishna's `RepoAnalysisOutput` producer into `POST /api/v1/sessions` right after Aryan's safe public GitHub clone/filter step. Verify real repository hotspots pass `validate_code_evidence` and produce `>= 3` grounded questions.
5. **Add Real LLM Provider Adapter (Behind Protocols):** Implement a single provider adapter (reading API keys from env vars) satisfying `QuestionPlannerLLM`, `AnswerEvaluatorLLM`, and `ReportLLM` with prompt-injection delimiters, keeping deterministic fallback active on timeout/schema failure.
6. **Connect Akshara's Frontend & Run Prepared-Repo Smoke Tests:** Point the UI at `/api/v1/sessions`, `/answers`, and `/report`, then test the full flow on a prepared public repository using typed answers from start to final 4-dimension `VivaReport`.
