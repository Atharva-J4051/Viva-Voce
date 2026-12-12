# What the frontend assumes about the API

Section 8 of the build guide names the routes but leaves some fields open.
Agree these with Aryan and Atharva, then update `docs/API_CONTRACT.md`.

| Where | Assumed shape |
|---|---|
| `evidence[]` item | `{ evidence_id, file_path, symbol, start_line, end_line, snippet }`; `snippet` is exactly lines `start_line` to `end_line` |
| `/answer` `assessment` | `{ status, short_feedback }` |
| `/answer` `follow_up`, `next_question` | same shape as the `/start` reply; both `null` or absent means the viva is finished |
| `/report` `rubric[]` | `{ dimension, score (0 to 4), reason, transcript_turn_ids?, evidence_ids? }` |
| `/report` `transcript[]` | `{ turn_id, question, answer, is_follow_up? }` |
| `/report` `evidence[]` | same shape as above |
| `/report` `limitations[]` | strings |
| `/report` extras | `strengths?`, `improvement_areas?`, `human_review_note?` |
| Errors | HTTP status, optionally `{ "error": { "code": "invalid_url" \| "repo_unavailable" \| "clone_timeout" \| "unsupported_code" } }` |
| Question count | the frontend sends `question_count: 3` and shows "of 3" |
