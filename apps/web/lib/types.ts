// Shared frontend UI models and backend /api/v1 DTO definitions (aligned with backend/app/schemas/api.py).

export type BackendAnswerType = "main" | "followup";
export type BackendSessionStatus =
  | "created"
  | "in_progress"
  | "awaiting_followup"
  | "completed"
  | "insufficient_evidence"
  | "failed";
export type BackendAssessmentLabel =
  | "sufficient"
  | "incomplete"
  | "vague"
  | "inconsistent"
  | "incorrect"
  | "not_assessable";

export interface BackendCodeEvidence {
  hotspot_id: string;
  file_path: string;
  symbol_name: string;
  start_line: number;
  end_line: number;
  snippet: string;
}

export interface BackendCodeReference {
  file_path: string;
  symbol_name: string;
  start_line: number;
  end_line: number;
}

export interface BackendActiveQuestionPayload {
  question_id: string;
  parent_question_id?: string | null;
  order: number;
  turn_type: BackendAnswerType;
  cognitive_tier: string;
  prompt: string;
  evidence: BackendCodeEvidence;
}

export interface BackendSessionStateResponse {
  session_id: string;
  repo_url: string;
  status: BackendSessionStatus;
  total_questions: number;
  current_question_index: number;
  analysis_warnings: string[];
  active_question: BackendActiveQuestionPayload | null;
}

export interface BackendLastEvaluationPayload {
  question_id: string;
  turn_type: BackendAnswerType;
  assessment_label: BackendAssessmentLabel;
  comprehension_summary: string;
}

export interface BackendSubmitAnswerResponse {
  session_id: string;
  status: BackendSessionStatus;
  current_question_index: number;
  total_questions: number;
  last_evaluation: BackendLastEvaluationPayload;
  next_question: BackendActiveQuestionPayload | null;
}

export interface BackendRubricItem {
  dimension: string;
  label: string;
  score: number;
  insufficient_evidence: boolean;
  rationale: string;
  transcript_refs: string[];
  code_evidence: BackendCodeReference[];
}

export interface BackendTranscriptFollowUp {
  followup_id: string;
  prompt: string;
  student_answer: string;
  assessment_label: BackendAssessmentLabel;
  comprehension_summary: string;
}

export interface BackendTranscriptEntry {
  question_id: string;
  order: number;
  cognitive_tier: string;
  question_prompt: string;
  student_answer: string;
  assessment_label: BackendAssessmentLabel;
  comprehension_summary: string;
  code_evidence: BackendCodeReference;
  followup?: BackendTranscriptFollowUp | null;
}

export interface BackendVivaReport {
  session_id: string;
  repo_url: string;
  generated_at: string;
  overall_summary: string;
  rubric: BackendRubricItem[];
  transcript: BackendTranscriptEntry[];
  limitations: string[];
  human_review_note: string;
}

// Frontend UI view models
export interface FunctionInfo { name: string; start_line: number; end_line: number }
export interface FileInfo { path: string; language: string; functions: FunctionInfo[] }
export interface Hotspot { file_path: string; symbol: string; start_line: number; end_line: number; reason: string }

export interface AnalyzeResponse {
  session_id: string;
  repo_name: string;
  repo_url?: string;
  status?: BackendSessionStatus;
  total_questions?: number;
  analysis_warnings?: string[];
  active_question?: Question | null;
  languages: string[];
  files: FileInfo[];
  hotspots: Hotspot[];
}

export interface Evidence {
  evidence_id: string;
  file_path: string;
  symbol: string;
  start_line: number;
  end_line: number;
  snippet: string;
}

export interface Question {
  question_id: string;
  parent_question_id?: string | null;
  order?: number;
  turn_type?: BackendAnswerType;
  tier: string;
  question: string;
  evidence: Evidence[];
}

export interface Assessment { status: string; short_feedback: string }

export interface AnswerResponse {
  status?: BackendSessionStatus;
  current_question_index?: number;
  total_questions?: number;
  assessment: Assessment;
  follow_up?: Question | null;
  next_question?: Question | null;
}

export interface RubricItem {
  dimension: string;
  label?: string;
  score: number;
  insufficient_evidence?: boolean;
  reason: string;
  transcript_turn_ids?: string[];
  evidence_ids?: string[];
}

export interface Turn {
  turn_id: string;
  question: string;
  answer: string;
  is_follow_up?: boolean;
  assessment_label?: string;
  comprehension_summary?: string;
}

export interface Report {
  session_id?: string;
  repo_url?: string;
  overall_summary?: string;
  rubric: RubricItem[];
  transcript: Turn[];
  evidence: Evidence[];
  limitations: string[];
  strengths?: string[];
  improvement_areas?: string[];
  human_review_note?: string;
}

export interface Api {
  analyze(repoUrl: string): Promise<AnalyzeResponse>;
  start(sessionId: string, questionCount: number): Promise<Question>;
  answer(
    sessionId: string,
    questionId: string,
    answerText: string,
    answerType?: BackendAnswerType,
  ): Promise<AnswerResponse>;
  report(sessionId: string): Promise<Report>;
}
