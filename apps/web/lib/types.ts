// Shapes from section 8 of the build guide. Fields the guide does not define are
// listed in API_ASSUMPTIONS.md. Confirm them with Aryan and Atharva.

export interface FunctionInfo { name: string; start_line: number; end_line: number }
export interface FileInfo { path: string; language: string; functions: FunctionInfo[] }
export interface Hotspot { file_path: string; symbol: string; start_line: number; end_line: number; reason: string }

export interface AnalyzeResponse {
  session_id: string;
  repo_name: string;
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

export interface Question { question_id: string; tier: string; question: string; evidence: Evidence[] }

export interface Assessment { status: string; short_feedback: string }

export interface AnswerResponse {
  assessment: Assessment;
  follow_up?: Question | null;
  next_question?: Question | null;
}

export interface RubricItem {
  dimension: string;
  score: number;
  reason: string;
  transcript_turn_ids?: string[];
  evidence_ids?: string[];
}

export interface Turn { turn_id: string; question: string; answer: string; is_follow_up?: boolean }

export interface Report {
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
  answer(sessionId: string, questionId: string, answerText: string): Promise<AnswerResponse>;
  report(sessionId: string): Promise<Report>;
}
