# Frontend–Backend API Integration Contract (`apps/web`)

Aligned with `backend/app/api/routes.py` and `backend/app/schemas/api.py` (`docs/API_CONTRACT.md`).

| Frontend Action | Backend Endpoint | Request / Response Mapping |
|---|---|---|
| `api.analyze(repoUrl)` | `POST /api/v1/sessions` | Sends `{ github_url }`. Parses `SessionStateResponse` (`session_id`, `repo_url`, `status`, `total_questions`, `analysis_warnings`, `active_question`). |
| `api.start(sessionId)` | `GET /api/v1/sessions/{sessionId}` | Fetches `SessionStateResponse` and maps `active_question` (`prompt` -> `question`, `cognitive_tier` -> `tier`, single `evidence` -> `[Evidence]`). |
| `api.answer(sessionId, questionId, answerText, answerType)` | `POST /api/v1/sessions/{sessionId}/answers` | Sends `{ question_id, answer_type, answer_text, input_mode: "typed" }`. Maps `SubmitAnswerResponse` (`last_evaluation` -> `assessment`, `next_question` -> `follow_up` or `next_question`). |
| `api.report(sessionId)` | `GET /api/v1/sessions/{sessionId}/report` | Parses `VivaReport` (`rubric[]` 0–4 scores + `rationale`, `transcript[]` flattened with optional `followup`, `limitations[]`, `human_review_note`). |
| Error Envelope | `{ error: { code, message, details } }` | Maps `INVALID_GITHUB_URL`, `REPO_NOT_FOUND_OR_PRIVATE`, `INGESTION_OR_LLM_TIMEOUT`, `INSUFFICIENT_CODE_EVIDENCE`, `REPO_TOO_LARGE`, `SESSION_NOT_FOUND`, `INVALID_SESSION_STATE`, `REPORT_NOT_READY`, `VALIDATION_ERROR` while preserving `error.message`. |
