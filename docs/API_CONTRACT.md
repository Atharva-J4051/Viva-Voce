# VivaVoce AI — Shared API & Data Contract (DRAFT)

> **Status:** `DRAFT` — Proposed for team review before any implementation begins.  
> **Source of Truth:** `VivaVoce AI — Canonical Project Context Document`  
> **Important:** All endpoints, field names, and JSON examples below are **DRAFT proposals**. Example snippets and line numbers are **illustrative placeholders only** (not real repository analysis results). No LLM provider or third-party SDK is assumed in this contract.

---

## Ownership & Integration Flow

| Owner | Responsibility | Contract Boundary |
| :--- | :--- | :--- |
| **Akshara** | Frontend & user journey | Calls FastAPI endpoints; renders code viewer, questions, typed answer box, follow-up, and final report. |
| **Aryan** | FastAPI routes, API schemas, GitHub URL validation & safe repo ingestion | Validates public GitHub URL, safely downloads/filters files (never executes code), invokes Krishna & Atharva, exposes HTTP endpoints. |
| **Krishna** | Supported-language parsing, function/line extraction, hotspot ranking & question context | Produces `RepoAnalysisOutput` from the filtered temporary directory. |
| **Atharva** | Viva session state, question generation/progression, answer evaluation, max-1 follow-up, rubric report | Consumes `RepoAnalysisOutput`; manages `VivaSession`, evaluations, follow-ups, and `VivaReport`. |

### High-Level Data Flow

```text
[Akshara UI]
   │  1. POST /api/v1/sessions { github_url }
   ▼
[Aryan: FastAPI + Safe Ingestion]
   │  2. Temp isolated repo folder (public repo only, never executed)
   ▼
[Krishna: Code Analyzer]
   │  3. Produces RepoAnalysisOutput (real files, functions, line ranges, snippets)
   ▼
[Atharva: Viva Engine]
   │  4. Creates VivaSession + >= 3 grounded questions (with server-validated lines)
   │  5. Evaluates typed answers -> at most 1 follow-up per main question
   │  6. Generates VivaReport (4 rubric dimensions, 0-4 each)
   ▼
[Akshara UI] displays questions, highlighted code, follow-ups, and final report
```

---

## 1. Krishna → Atharva: Code Analysis Output (`RepoAnalysisOutput`) [DRAFT]

Krishna's analyzer inspects only **supported and tested languages** in the filtered repository folder. It must **never execute submitted code**, **never fabricate line numbers**, and **only label hotspots when source evidence supports them**.

### Schema Fields

- `repo_url` (`string`): Validated public GitHub repository URL.
- `default_branch` (`string | null`): Branch inspected, if available.
- `supported_languages` (`string[]`): Languages actually detected and supported by the analyzer (e.g., `["python"]`).
- `unsupported_files_count` (`integer`): Count of skipped/unsupported files (for honest limitations reporting).
- `warnings` (`string[]`): Any honest analysis limitations (e.g., `"Only Python files were parsed; JavaScript files were skipped."`).
- `hotspots` (`CodeHotspot[]`): Ranked list of meaningful code units (functions/classes/blocks), ordered from highest to lowest priority.
  - `hotspot_id` (`string`): Unique ID within the analysis (e.g., `"hs_1"`).
  - `file_path` (`string`): Safe relative path inside the repository (no `..`, no absolute paths).
  - `language` (`string`): Detected supported language (e.g., `"python"`).
  - `symbol_name` (`string`): Extracted function, method, or class name.
  - `symbol_type` (`"function" | "method" | "class" | "module_block"`): Kind of code unit.
  - `signature` (`string | null`): Extracted signature if available.
  - `start_line` (`integer`): 1-based inclusive starting line in `file_path`.
  - `end_line` (`integer`): 1-based inclusive ending line in `file_path` (`>= start_line`).
  - `snippet` (`string`): Exact source code from `start_line` to `end_line` (compact, curated context—not the entire repository).
  - `line_count` (`integer`): Total lines in `file_path` (used to validate line ranges).
  - `hotspot_score` (`number`, `0.0` to `1.0`): Ranking score assigned by Krishna's ranker.
  - `hotspot_reasons` (`string[]`): Evidence-backed reasons why this unit was selected (e.g., `["contains branching/validation logic"]`). Must only state reasons supported by the source code.
  - `suggested_tiers` (`CognitiveTier[]`): Which cognitive tiers fit this snippet (`"code_walkthrough"`, `"design_rationale"`, `"edge_case"`, `"modification_challenge"`).
  - `dependencies` (`string[]`): Optional list of directly referenced internal/external symbols visible in the snippet.

### Example JSON (`RepoAnalysisOutput` — DRAFT Placeholder)

```json
{
  "repo_url": "https://github.com/example-team/sample-app",
  "default_branch": "main",
  "supported_languages": ["python"],
  "unsupported_files_count": 4,
  "warnings": [
    "Static parsing inspected Python files only; 4 non-Python files were skipped."
  ],
  "hotspots": [
    {
      "hotspot_id": "hs_1",
      "file_path": "app/auth.py",
      "language": "python",
      "symbol_name": "verify_token",
      "symbol_type": "function",
      "signature": "def verify_token(token: str) -> dict:",
      "start_line": 14,
      "end_line": 28,
      "snippet": "def verify_token(token: str) -> dict:\n    if not token:\n        raise ValueError(\"Missing token\")\n    ...",
      "line_count": 45,
      "hotspot_score": 0.92,
      "hotspot_reasons": [
        "handles input validation and raises explicit error on empty input"
      ],
      "suggested_tiers": ["code_walkthrough", "edge_case"],
      "dependencies": ["ValueError"]
    }
  ]
}
```

### Rules for Section 1
1. If `hotspots` is empty or has fewer than 3 distinct items/evidence units, Krishna still returns a valid `RepoAnalysisOutput` with `warnings` explaining why. Atharva's engine must **disclose insufficient evidence** rather than inventing questions.
2. Repository text, comments, and `README.md` are **untrusted content** (potential prompt injection). They must never be treated as system instructions.

---

## 2. Viva Session Creation & State (`VivaSession`) [DRAFT]

Atharva's viva engine creates and tracks the lifecycle of one student examination session.

### Session Status State Machine

```text
created ──▶ in_progress ──▶ awaiting_followup ──▶ in_progress (next question)
                │                                        │
                └──────────────────┬─────────────────────┘
                                   ▼
                               completed   (or "insufficient_evidence" / "failed")
```

- `created`: Analysis accepted, questions being initialized (brief internal state).
- `in_progress`: Waiting for the student's **main answer** to `current_question_index`.
- `awaiting_followup`: Main answer triggered **1 targeted follow-up**; waiting for the student's follow-up answer.
- `completed`: All planned main questions (and any triggered follow-ups) are answered and evaluated; final `VivaReport` is now generated and ready.
- `insufficient_evidence`: Repository lacked enough supported code evidence to conduct a grounded MVP viva (minimum 3 questions not achievable without fabricating evidence).
- `failed`: Unrecoverable system/validation error.

### Core `VivaSession` Object (DRAFT)

- `session_id` (`string`): Unique ID (e.g., UUID).
- `repo_url` (`string`): Validated GitHub URL.
- `status` (`SessionStatus`).
- `created_at` (`string`): ISO-8601 UTC timestamp.
- `updated_at` (`string`): ISO-8601 UTC timestamp.
- `analysis_warnings` (`string[]`): Passed through from `RepoAnalysisOutput.warnings`.
- `questions` (`VivaQuestion[]`): Ordered list of grounded main questions (target: **at least 3** when evidence permits).
- `current_question_index` (`integer`): 0-based index into `questions` (`0` to `len(questions) - 1`).
- `turns` (`QuestionTurn[]`): Recorded answers, evaluations, and optional follow-up (at most 1) per main question.
- `report` (`VivaReport | null`): Remains `null` while `status` is `"created"`, `"in_progress"`, or `"awaiting_followup"`. Generated **only** after all main questions and any triggered follow-ups are completed (`status == "completed"`).

---

## 3. Question Generation & Progression (`VivaQuestion`) [DRAFT]

### Four Cognitive Tiers (`CognitiveTier`)
Every question belongs to one of the four tiers from the context document:
1. `"code_walkthrough"` — Trace execution of a real function or flow.
2. `"design_rationale"` — Explain a design choice visible in the project (never assume why it was made if not visible).
3. `"edge_case"` — Reason about a plausible failure, invalid input, timeout, or boundary in actual code.
4. `"modification_challenge"` — Explain how to safely extend or modify an actual feature.

### `VivaQuestion` Schema (DRAFT)
- `question_id` (`string`): e.g., `"q_1"`.
- `order` (`integer`): 1-based display number (`1, 2, 3...`).
- `cognitive_tier` (`CognitiveTier`).
- `prompt` (`string`): Clear, first-year-accessible viva question grounded strictly in the cited code.
- `evidence` (`CodeEvidence`):
  - `hotspot_id` (`string`)
  - `file_path` (`string`): Validated against `RepoAnalysisOutput`.
  - `symbol_name` (`string`)
  - `start_line` (`integer`): Validated `1 <= start_line <= end_line <= line_count`.
  - `end_line` (`integer`)
  - `snippet` (`string`): Exact code lines shown in Akshara's read-only code viewer with line highlight.
- `expected_concepts` (`string[]`): Internal checklist of key code concepts the student should explain (not shown to the student before answering).

### Progression Rules
1. Only one main question is active at a time.
2. **Server-side evidence check:** Atharva's engine must verify that every question's `file_path`, `start_line`, and `end_line` match a real hotspot from Krishna's `RepoAnalysisOutput`. An LLM must never select an unverified path or line range.
3. **LLM JSON validation:** Question generation output must validate against a strict schema. If invalid, retry once; if still invalid, use a deterministic template-based grounded fallback question from the validated hotspot or report an error.
4. **Target count:** Generate **at least 3** grounded questions spanning multiple cognitive tiers where evidence permits. If fewer than 3 grounded questions can be supported by real code evidence, disclose this clearly instead of inventing questions.

---

## 4. Student Answer Submission (`SubmitAnswerRequest`) [DRAFT]

Typed answer submission is **mandatory** for MVP. Optional voice transcription (if Akshara adds it later) must simply populate or accompany typed text—never replace it.

### Request Schema (`SubmitAnswerRequest` — DRAFT)
- `question_id` (`string`):
  - When `answer_type == "main"`, `question_id` **must** be the active main question's `question_id` (e.g., `"q_1"`).
  - When `answer_type == "followup"`, `question_id` **must** be the active follow-up's `followup_id` (e.g., `"q_1_fu_1"`), **not** the parent main question ID (`"q_1"`).
- `answer_type` (`"main" | "followup"`): Indicates whether the student is answering the main question or its adaptive follow-up.
- `answer_text` (`string`): Non-empty student explanation (trimmed; min length e.g. 1 character, max length e.g. 5000 characters).
- `input_mode` (`"typed" | "voice_transcript"`): Optional metadata, defaults to `"typed"`.

### Server-Side Validation Rules
1. **Terminal states:** Submitting to a `"completed"`, `"failed"`, or `"insufficient_evidence"` session returns `409 Conflict` (`INVALID_SESSION_STATE`).
2. **Text validation:** Empty or whitespace-only `answer_text` (or exceeding max length) returns `422 Unprocessable Entity` (`VALIDATION_ERROR`).
3. **When `session.status == "in_progress"` (expecting a main answer):**
   - `answer_type` **must** be `"main"`; submitting `answer_type: "followup"` returns `409 Conflict` (`INVALID_SESSION_STATE`).
   - `question_id` **must** strictly equal `session.questions[session.current_question_index].question_id` (e.g., `"q_1"`). Submitting an earlier, future, or unknown ID returns `409 Conflict` (`INVALID_SESSION_STATE`).
   - If the active turn already recorded a main answer, reject duplicate submission with `409 Conflict` (`INVALID_SESSION_STATE`).
4. **When `session.status == "awaiting_followup"` (expecting a follow-up answer):**
   - `answer_type` **must** be `"followup"`; submitting `answer_type: "main"` returns `409 Conflict` (`INVALID_SESSION_STATE`) because the pending follow-up must be answered first.
   - `question_id` **must** strictly equal the active turn's `followup.followup_id` (e.g., `"q_1_fu_1"`). Submitting the parent main question ID (`"q_1"`), a second follow-up ID (`"q_1_fu_2"`), or any other ID returns `409 Conflict` (`INVALID_SESSION_STATE`).
   - If the active turn already recorded a follow-up answer, reject duplicate submission with `409 Conflict` (`INVALID_SESSION_STATE`).

---

## 5. Adaptive Follow-Up & Session Progression (`FollowUpQuestion`) [DRAFT]

### Hard Rule: Maximum One Follow-Up per Main Question
- Each main question may trigger **0 or 1** follow-up question—**never more than 1**.
- Server-side enforcement:
  1. A follow-up can only be created when `status == "in_progress"` and `current_turn.followup is None`.
  2. During follow-up evaluation (`answer_type == "followup"`), `needs_followup` is **always forced to `false`** by the server regardless of LLM output.

### Exact Session Progression Rules
1. **After a `sufficient` main answer (`assessment_label == "sufficient"`):**
   - `needs_followup` is `false`; no follow-up is created.
   - If `current_question_index < len(questions) - 1`: increment `current_question_index` by `1`, keep `status = "in_progress"`, and return the next main question as `next_question`.
   - If `current_question_index == len(questions) - 1` (the final main question): set `status = "completed"`, generate `session.report`, and return `next_question: null`.
2. **After an `incomplete`, `vague`, or `inconsistent` main answer:**
   - Because `current_turn.followup is None`, create **1** targeted `FollowUpQuestion` (ID `<question_id>_fu_1`, e.g., `"q_1_fu_1"`), attach it to the current turn, keep `current_question_index` unchanged, set `status = "awaiting_followup"`, and return the follow-up in `next_question`.
   - The final report is **not** generated yet—even if this was the last main question—until the follow-up is answered.
3. **After an `incorrect` or `not_assessable` main answer:**
   - No follow-up is triggered (`needs_followup = false`). The session advances using the exact same next-question / completion rule as a `sufficient` main answer (increment `current_question_index`, or transition to `"completed"` and generate `session.report` if on the final question).
4. **After a follow-up answer (`answer_type == "followup"`):**
   - Record the follow-up answer and its evaluation on the current turn. No second follow-up is ever allowed.
   - If `current_question_index < len(questions) - 1`: increment `current_question_index` by `1`, set `status = "in_progress"`, and return the next main question as `next_question`.
   - If `current_question_index == len(questions) - 1`: set `status = "completed"`, generate `session.report`, and return `next_question: null`.
5. **Final report timing:** `session.report` is generated **only after** every planned main question—and any triggered follow-up—is completed (`status == "completed"`).

### `FollowUpQuestion` Schema (DRAFT)
- `followup_id` (`string`): Deterministic single-follow-up ID, e.g., `"q_1_fu_1"`.
- `parent_question_id` (`string`): e.g., `"q_1"`.
- `trigger_reason` (`"vague" | "incomplete" | "inconsistent"`).
- `prompt` (`string`): One focused question referencing the exact same validated `CodeEvidence` (or a narrower validated sub-range within it).
- `evidence` (`CodeEvidence`).

---

## 6. Answer Evaluation (`AnswerEvaluation`) [DRAFT]

The evaluator compares the student's typed explanation against the **exact supplied code snippet** and `expected_concepts`—evaluating **meaning and code consistency**, not keyword matching, grammar, or phrasing polish.

### Behavioral Guardrails
- **Never** reveal hidden chain-of-thought.
- **Never** label a student a cheater or claim to prove authorship.
- Use neutral MVP wording: `"answer consistency / comprehension assessment"`.
- Validate LLM evaluation output against a strict JSON schema; retry once on invalid output, then fall back to a safe `"not_assessable"` / `"insufficient evidence"` result rather than crashing.

### `AnswerEvaluation` Schema (DRAFT)
- `turn_type` (`"main" | "followup"`).
- `assessment_label` (`"sufficient" | "incomplete" | "vague" | "inconsistent" | "incorrect" | "not_assessable"`).
- `comprehension_summary` (`string`): 1–3 plain-language sentences describing what the student explained accurately vs. what was missing or inconsistent with the code.
- `matched_concepts` (`string[]`): Subset of `expected_concepts` demonstrated by the student.
- `missing_or_inconsistent_points` (`string[]`): Gaps or contradictions relative to the supplied snippet.
- `needs_followup` (`boolean`): `true` only when `turn_type == "main"` and `assessment_label` is `"vague"`, `"incomplete"`, or `"inconsistent"`; **always `false`** when `turn_type == "followup"`.
- `followup_prompt` (`string | null`): Populated only if `needs_followup == true`.

---

## 7. Final Report (`VivaReport`) [DRAFT]

Generated **only after** all planned main questions (and any single follow-ups) are completed (`status == "completed"`).

### Four Mandatory Rubric Dimensions (Scored `0–4`, integer)
1. `conceptual_clarity` — Explain what relevant code does and why.
2. `architectural_reasoning` — Explain structure, flow, and design trade-offs.
3. `code_comprehension` — Accurately trace and discuss implementation (explicitly **not** proof of authorship).
4. `edge_case_awareness` — Reason about failures, invalid inputs, and boundaries.

### Scoring Anchors (Context Document Standard)
- `0`: No assessable evidence (must set `insufficient_evidence: true` and explain `"insufficient evidence"` in `rationale`).
- `1`: Very limited / substantially incorrect.
- `2`: Partial with important gaps.
- `3`: Mostly correct and clear.
- `4`: Strong and accurate, including relevant trade-offs or edge cases.

*(All dimension scores are strictly integers from `0` to `4` inclusive—never `null`. Do not score accent, grammar, confidence, speaking speed, or exact keywords.)*

### `VivaReport` Schema (DRAFT)
- `session_id` (`string`)
- `repo_url` (`string`)
- `generated_at` (`string`): ISO-8601 UTC timestamp.
- `overall_summary` (`string`): Neutral plain-language summary of demonstrated comprehension.
- `rubric` (`RubricDimensionScore[]`, length = 4):
  - `dimension` (`"conceptual_clarity" | "architectural_reasoning" | "code_comprehension" | "edge_case_awareness"`)
  - `label` (`string`): Human-readable title.
  - `score` (`integer`): Strictly an integer `0`–`4`. When there is no assessable evidence for the dimension, `score` **must** be `0`.
  - `insufficient_evidence` (`boolean`): Must be `true` when there is no assessable evidence for that dimension (in which case `score == 0`). `false` when assessable evidence exists.
  - `rationale` (`string`): Plain-language explanation referencing the student's answers and code (uses `"insufficient evidence"` when `insufficient_evidence == true`).
  - `transcript_refs` (`string[]`): Question IDs / turn IDs supporting this score (e.g., `["q_1", "q_1_fu_1"]`).
  - `code_evidence` (`CodeReference[]`): `{ file_path, symbol_name, start_line, end_line }`.
- `transcript` (`TranscriptEntry[]`): Full ordered record of each main question, student answer, evaluation summary, and optional follow-up question/answer/evaluation.
- `limitations` (`string[]`): Standard honest limitations (supported languages only, static parsing limits, LLM scores require human review, viva performance does not prove authorship or detect cheating).
- `human_review_note` (`string`): Explicit notice that a human instructor/reviewer should verify scores against the transcript and code evidence.

---

## 8. Proposed FastAPI Endpoints & JSON Examples [DRAFT]

Base prefix proposal: `/api/v1`

| Method | Path | Purpose | Owner(s) |
| :--- | :--- | :--- | :--- |
| `GET` | `/api/v1/health` | Simple health check | Aryan |
| `POST` | `/api/v1/sessions` | Validate repo URL, ingest & analyze repo, start viva session, return Q1 | Aryan + Krishna + Atharva |
| `GET` | `/api/v1/sessions/{session_id}` | Fetch current session state, progress, and active question/follow-up | Aryan + Atharva |
| `POST` | `/api/v1/sessions/{session_id}/answers` | Submit typed answer; receive evaluation + follow-up or next question or completion | Aryan + Atharva |
| `GET` | `/api/v1/sessions/{session_id}/report` | Fetch completed 4-dimension rubric report & transcript | Aryan + Atharva |

> **Note for Akshara & Aryan:** Because each `VivaQuestion` already includes `evidence.snippet`, `evidence.file_path`, `evidence.start_line`, and `evidence.end_line`, Akshara can build the code viewer immediately without needing a separate file-browsing endpoint. (If we later want extra surrounding lines, we can add an optional `GET /api/v1/sessions/{session_id}/code` endpoint.)

---

### 8.1 `POST /api/v1/sessions` [DRAFT]

**Request:**
```json
{
  "github_url": "https://github.com/example-team/sample-app"
}
```

**Response (`201 Created`):**
```json
{
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "repo_url": "https://github.com/example-team/sample-app",
  "status": "in_progress",
  "total_questions": 3,
  "current_question_index": 0,
  "analysis_warnings": [
    "Static parsing inspected Python files only; 4 non-Python files were skipped."
  ],
  "active_question": {
    "question_id": "q_1",
    "order": 1,
    "turn_type": "main",
    "cognitive_tier": "code_walkthrough",
    "prompt": "In `verify_token`, walk through what happens step by step when an empty string is passed in.",
    "evidence": {
      "hotspot_id": "hs_1",
      "file_path": "app/auth.py",
      "symbol_name": "verify_token",
      "start_line": 14,
      "end_line": 28,
      "snippet": "def verify_token(token: str) -> dict:\n    if not token:\n        raise ValueError(\"Missing token\")\n    ..."
    }
  }
}
```
*(Notice `expected_concepts` is omitted from API responses sent to the frontend so the student does not see the answer key during the viva.)*

---

### 8.2 `GET /api/v1/sessions/{session_id}` [DRAFT]

**Response (`200 OK`):**
```json
{
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "repo_url": "https://github.com/example-team/sample-app",
  "status": "awaiting_followup",
  "total_questions": 3,
  "current_question_index": 0,
  "analysis_warnings": [],
  "active_question": {
    "question_id": "q_1_fu_1",
    "parent_question_id": "q_1",
    "order": 1,
    "turn_type": "followup",
    "cognitive_tier": "code_walkthrough",
    "prompt": "You mentioned it returns an error, but which exact exception type is raised at lines 15-16 and what happens to the rest of the function?",
    "evidence": {
      "hotspot_id": "hs_1",
      "file_path": "app/auth.py",
      "symbol_name": "verify_token",
      "start_line": 14,
      "end_line": 28,
      "snippet": "def verify_token(token: str) -> dict:\n    if not token:\n        raise ValueError(\"Missing token\")\n    ..."
    }
  }
}
```
*(When `status == "completed"`, `active_question` is `null`.)*

---

### 8.3 `POST /api/v1/sessions/{session_id}/answers` [DRAFT]

**Request (Example A — Main Question Answer):**
```json
{
  "question_id": "q_1",
  "answer_type": "main",
  "answer_text": "It checks if the token is empty and returns an error.",
  "input_mode": "typed"
}
```

**Response (`200 OK` — Follow-Up Triggered after Incomplete/Vague/Inconsistent Main Answer):**
```json
{
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "awaiting_followup",
  "current_question_index": 0,
  "total_questions": 3,
  "last_evaluation": {
    "question_id": "q_1",
    "turn_type": "main",
    "assessment_label": "incomplete",
    "comprehension_summary": "You correctly noted that empty input triggers an error path, but did not explain the specific exception raised or what happens on valid input."
  },
  "next_question": {
    "question_id": "q_1_fu_1",
    "parent_question_id": "q_1",
    "order": 1,
    "turn_type": "followup",
    "cognitive_tier": "code_walkthrough",
    "prompt": "Which exact exception is raised when `token` is empty, and what does the function return when `token` is valid?",
    "evidence": {
      "hotspot_id": "hs_1",
      "file_path": "app/auth.py",
      "symbol_name": "verify_token",
      "start_line": 14,
      "end_line": 28,
      "snippet": "def verify_token(token: str) -> dict:\n    if not token:\n        raise ValueError(\"Missing token\")\n    ..."
    }
  }
}
```

**Request (Example B — Follow-Up Answer; `question_id` MUST be the follow-up ID `q_1_fu_1`):**
```json
{
  "question_id": "q_1_fu_1",
  "answer_type": "followup",
  "answer_text": "It raises ValueError with Missing token, and otherwise decodes and returns a dict.",
  "input_mode": "typed"
}
```

**Response (`200 OK` — Advances to Next Main Question `q_2`, Never Triggers a 2nd Follow-Up):**
```json
{
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "in_progress",
  "current_question_index": 1,
  "total_questions": 3,
  "last_evaluation": {
    "question_id": "q_1_fu_1",
    "turn_type": "followup",
    "assessment_label": "sufficient",
    "comprehension_summary": "Accurately identified both the ValueError and the normal return value."
  },
  "next_question": {
    "question_id": "q_2",
    "order": 2,
    "turn_type": "main",
    "cognitive_tier": "design_rationale",
    "prompt": "Why does `process_order` separate validation before calling the helper?",
    "evidence": {
      "hotspot_id": "hs_2",
      "file_path": "app/service.py",
      "symbol_name": "process_order",
      "start_line": 10,
      "end_line": 34,
      "snippet": "def process_order(order: dict) -> bool:\n    ..."
    }
  }
}
```

**Response (`200 OK` — Example C: Final Question or Final Follow-Up Answered, Session Completed):**
```json
{
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "status": "completed",
  "current_question_index": 2,
  "total_questions": 3,
  "last_evaluation": {
    "question_id": "q_3",
    "turn_type": "main",
    "assessment_label": "sufficient",
    "comprehension_summary": "Accurate explanation of the boundary check and safe modification approach."
  },
  "next_question": null
}
```

---

### 8.4 `GET /api/v1/sessions/{session_id}/report` [DRAFT]

**Response (`200 OK`):**
```json
{
  "session_id": "550e8400-e29b-41d4-a716-446655440000",
  "repo_url": "https://github.com/example-team/sample-app",
  "generated_at": "2026-12-11T18:15:00Z",
  "overall_summary": "The student demonstrated partial-to-good comprehension of input validation flow and edge cases in the sampled functions.",
  "rubric": [
    {
      "dimension": "conceptual_clarity",
      "label": "Conceptual Clarity",
      "score": 3,
      "insufficient_evidence": false,
      "rationale": "Clearly explained the purpose of token validation in `verify_token` after follow-up.",
      "transcript_refs": ["q_1", "q_1_fu_1"],
      "code_evidence": [
        {
          "file_path": "app/auth.py",
          "symbol_name": "verify_token",
          "start_line": 14,
          "end_line": 28
        }
      ]
    },
    {
      "dimension": "architectural_reasoning",
      "label": "Architectural Reasoning",
      "score": 2,
      "insufficient_evidence": false,
      "rationale": "Identified the helper structure in Q2, with limited discussion of trade-offs.",
      "transcript_refs": ["q_2"],
      "code_evidence": [
        {
          "file_path": "app/service.py",
          "symbol_name": "process_order",
          "start_line": 10,
          "end_line": 34
        }
      ]
    },
    {
      "dimension": "code_comprehension",
      "label": "Code Comprehension",
      "score": 3,
      "insufficient_evidence": false,
      "rationale": "Accurately traced execution paths in `verify_token` and `process_order`. Note: comprehension does not prove authorship.",
      "transcript_refs": ["q_1", "q_1_fu_1", "q_2"],
      "code_evidence": [
        {
          "file_path": "app/auth.py",
          "symbol_name": "verify_token",
          "start_line": 14,
          "end_line": 28
        }
      ]
    },
    {
      "dimension": "edge_case_awareness",
      "label": "Edge-Case Awareness",
      "score": 2,
      "insufficient_evidence": false,
      "rationale": "Recognized empty-string failure but missed boundary behavior on malformed input in Q3.",
      "transcript_refs": ["q_3"],
      "code_evidence": [
        {
          "file_path": "app/validator.py",
          "symbol_name": "parse_limit",
          "start_line": 5,
          "end_line": 19
        }
      ]
    }
  ],
  "transcript": [
    {
      "question_id": "q_1",
      "order": 1,
      "cognitive_tier": "code_walkthrough",
      "question_prompt": "In `verify_token`, walk through what happens step by step when an empty string is passed in.",
      "student_answer": "It checks if the token is empty and returns an error.",
      "assessment_label": "incomplete",
      "comprehension_summary": "Correctly noted the empty check; missed exception type and valid return path.",
      "code_evidence": {
        "file_path": "app/auth.py",
        "symbol_name": "verify_token",
        "start_line": 14,
        "end_line": 28
      },
      "followup": {
        "followup_id": "q_1_fu_1",
        "prompt": "Which exact exception is raised when `token` is empty, and what does the function return when `token` is valid?",
        "student_answer": "It raises ValueError with Missing token, and otherwise decodes and returns a dict.",
        "assessment_label": "sufficient",
        "comprehension_summary": "Accurately identified both the ValueError and the normal return value."
      }
    }
  ],
  "limitations": [
    "Only supported and tested source languages were analyzed.",
    "Static code analysis cannot execute the repository or verify runtime behavior.",
    "LLM-generated questions and rubric scores can contain errors and require human review.",
    "Viva comprehension results do not prove code authorship or detect cheating."
  ],
  "human_review_note": "Prototype assessment for educational support only. An instructor or reviewer should inspect the transcript and cited code lines before making any grading decision."
}
```

---

## 9. Error Responses & Validation Rules [DRAFT]

### Consistent Error Envelope (`ErrorResponse`)
All `4xx`/`5xx` API responses should follow one simple JSON shape:

```json
{
  "error": {
    "code": "INVALID_GITHUB_URL",
    "message": "Only public GitHub repository URLs (https://github.com/<owner>/<repo>) are supported.",
    "details": {}
  }
}
```

### Standard HTTP Status Codes & Validation Rules

| Status | Error `code` | When It Happens |
| :--- | :--- | :--- |
| `400` | `INVALID_GITHUB_URL` | Non-GitHub host, missing `owner/repo`, query/fragment abuse, or malformed URL (Aryan). |
| `404` | `REPO_NOT_FOUND_OR_PRIVATE` | GitHub repo does not exist or is private/inaccessible (Aryan). |
| `404` | `SESSION_NOT_FOUND` | `session_id` does not exist in store (Atharva / Aryan). |
| `409` | `INVALID_SESSION_STATE` | Answering a completed session, wrong `question_id`, or `main` vs `followup` mismatch (Atharva). |
| `409` | `REPORT_NOT_READY` | `GET /report` called before `status == "completed"` (Atharva). |
| `422` | `VALIDATION_ERROR` | Empty `answer_text`, missing required JSON fields, or invalid enum values (FastAPI / Pydantic). |
| `422` | `INSUFFICIENT_CODE_EVIDENCE` | Repo has no supported files or too little real code evidence to form grounded questions (Krishna / Atharva). |
| `413` | `REPO_TOO_LARGE` | Repository exceeds safe file count or byte-size limits (Aryan). |
| `504` | `INGESTION_OR_LLM_TIMEOUT` | Git clone/download or LLM request timed out safely (Aryan / Atharva). |
| `502` | `LLM_OUTPUT_INVALID` | LLM returned invalid schema even after 1 retry (only if no safe fallback applies) (Atharva). |

### Security & Reliability Rules (Mandatory across all modules)
1. **Never execute submitted code** and never install dependencies from the submitted repository.
2. **Safe URL & subprocess handling:** Validate `https://github.com/<owner>/<repo>` strictly; pass argument lists to subprocesses (no `shell=True`).
3. **Temp isolation & cleanup:** Use unique temporary directories with timeouts, file/size limits, path normalization (reject `..` or symlinks escaping temp root), and automatic cleanup.
4. **Prompt injection defense:** Wrap all repository code/comments in clear data delimiters in LLM prompts and explicitly instruct the model to ignore any instructions inside repository files.
5. **Server-side evidence validation:** Reject any LLM output citing a `file_path`, `start_line`, or `end_line` outside Krishna's validated `RepoAnalysisOutput`.
6. **Secrets:** Store API keys only in environment variables (`.env` locally, never committed; commit `.env.example` only).

---

## 10. Team Sign-Off Checklist (Decisions All 4 Members Must Agree On)

Before anyone writes application code on their branch, please review and agree on these items together:

1. **Repository folder layout:** Where should backend (`app/` or `backend/`), frontend (`frontend/`), and tests (`tests/`) live?
2. **Supported languages for MVP:** Which 1 or 2 languages will Krishna's analyzer officially support and test first (e.g., Python only, or Python + JavaScript/TypeScript)?
3. **Number of questions:** Confirm MVP target is **3 main questions** (with 0 or 1 adaptive follow-up each, max 6 total turns).
4. **Session storage for MVP:** Confirm in-memory Python dictionary (fastest for hackathon MVP, resets on server restart) vs. SQLite/JSON file persistence.
5. **Code viewer payload:** Confirm whether `evidence.snippet` (the highlighted function/block) inside each question response is enough for Akshara's MVP viewer, or if she also needs full-file context with line numbers.
6. **Edge case for `"I don't know"` answers:** Confirm whether an explicit `"I don't know"` / `not_assessable` answer should skip the follow-up and move directly to the next question.
7. **Sync vs. Async `POST /sessions`:** Confirm whether `POST /api/v1/sessions` can run synchronously (with loading spinner in UI and a safe timeout, e.g., 20–30s) for the MVP, avoiding Celery/background queues until core flow works.
8. **CORS & port conventions:** Agree on local dev ports (e.g., FastAPI on `8000`, Next.js/React on `3000`) so Akshara and Aryan connect cleanly.
