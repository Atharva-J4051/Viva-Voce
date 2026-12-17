export type ExamState =
  | "created"
  | "analyzing"
  | "ready"
  | "consented"
  | "round1"
  | "waiting_judge"
  | "round2"
  | "not_passed"
  | "complete"
  | "finalized";

export type Round1Decision = "passed" | "not_passed" | "waiting";
export type TrafficLight = "green" | "amber" | "red" | "grey";
export type AnswerJobStatus =
  | "recorded"
  | "transcribing"
  | "checking_claims"
  | "scoring"
  | "scored"
  | "needs_review";

export type CoverageStatus =
  | "not_asked"
  | "strong"
  | "partial"
  | "weak"
  | "needs_review";

export interface ActiveStudentQuestion {
  question_id: string;
  round: number;
  module: string;
  function_name: string;
  tier: string;
  text: string;
  file: string;
  start: number;
  end: number;
  snippet: string;
  is_followup: boolean;
  hints_used: number;
  revealed_hints: string[];
  hints_remaining: number;
}

export interface CorrectionSuggestion {
  suggestion_id: string;
  spoken_phrase: string;
  suggested_symbol: string;
  start_index: number;
  end_index: number;
  accepted: boolean | null;
}

export interface AudioAnswerPayload {
  answer_id: string;
  question_id: string;
  raw_text: string;
  stt_quality: string;
  corrections: CorrectionSuggestion[];
  status: AnswerJobStatus;
  acknowledgement: string;
}

export interface LastAnswerPayload {
  answer_id: string;
  question_id: string;
  final_text?: string;
  status: AnswerJobStatus;
  acknowledgement: string;
}

export interface StudentExamView {
  exam_id: string;
  student: string;
  repo_url: string;
  repo_name: string;
  state: ExamState;
  paused: boolean;
  pause_reason: string;
  is_python_repo: boolean;
  is_rehearsed_demo: boolean;
  files_read_count: number;
  functions_found_count: number;
  facts_extracted_count: number;
  warnings: string[];
  modules: string[];
  total_time_seconds: number;
  round_time_seconds: number;
  total_remaining_seconds: number;
  round_remaining_seconds: number;
  round1_status: Round1Decision | null;
  active_question: ActiveStudentQuestion | null;
  incident_count: number;
  leave_count: number;
  integrity_warning: string | null;
  fair_scoring_notice: string;
  fact_checking_available: boolean;
  last_answer?: LastAnswerPayload;
  audio_answer?: AudioAnswerPayload;
}

export interface KeyPointRecord {
  fact_id: string;
  description: string;
  kind: string;
}

export interface EvaluatedClaimView {
  claim_id?: string;
  text?: string;
  quote?: string;
  predicate: string;
  verdict: "supported" | "contradicted" | "unverifiable";
  matched_fact_id?: string | null;
  fact_ids?: string[];
  lines?: number[];
  reason?: string;
  explanation?: string;
}

export interface ScorePartsView {
  correctness: number;
  completeness: number;
  consistency: number;
  depth: number;
}

export interface AnswerScoreView {
  correctness?: number;
  completeness?: number;
  consistency?: number;
  depth?: number;
  parts?: ScorePartsView;
  hint_penalty?: number;
  hint_deduction?: number;
  ai_total: number | null;
  traffic_light?: TrafficLight;
  light?: TrafficLight;
  needs_human_review?: boolean;
  review_reason?: string;
  needs_review_reason?: string | null;
  judge_total: number | null;
  judge_reason: string | null;
  effective_total?: number;
  rubric_note?: string;
}

export function normalizeClaim(claim: EvaluatedClaimView) {
  return {
    text: claim.quote || claim.text || "",
    verdict: claim.verdict,
    reason: claim.explanation || claim.reason || "",
    lines: claim.lines || [],
  };
}

export function normalizeScore(score: AnswerScoreView) {
  const light: TrafficLight = score.light ?? score.traffic_light ?? "grey";
  const correctness = score.parts?.correctness ?? score.correctness ?? 0;
  const completeness = score.parts?.completeness ?? score.completeness ?? 0;
  const consistency = score.parts?.consistency ?? score.consistency ?? 0;
  const depth = score.parts?.depth ?? score.depth ?? 0;
  const aiTotal = score.ai_total;
  const effectiveTotal =
    score.effective_total ?? score.judge_total ?? aiTotal ?? 0;
  const needsReview =
    score.needs_human_review ??
    (light === "grey" || Boolean(score.needs_review_reason));
  const reviewReason =
    score.needs_review_reason ?? score.review_reason ?? "";
  return {
    light,
    correctness,
    completeness,
    consistency,
    depth,
    aiTotal,
    effectiveTotal,
    needsReview,
    reviewReason,
    judgeTotal: score.judge_total,
    judgeReason: score.judge_reason,
  };
}

export interface JudgeQuestionGuide {
  question_id: string;
  round: number;
  module: string;
  function_name: string;
  tier: string;
  text: string;
  plain_english: string;
  good_answer: string;
  key_points: KeyPointRecord[];
  file: string;
  start: number;
  end: number;
  snippet: string;
}

export interface JudgeAnswerRecord {
  answer_id: string;
  question_id: string;
  round: number;
  module: string;
  function_name: string;
  question_text: string;
  file: string;
  start: number;
  end: number;
  snippet: string;
  mode: string;
  raw_text: string;
  final_text: string;
  stt_quality: string;
  hints_used: number;
  status: AnswerJobStatus;
  claims: EvaluatedClaimView[];
  score: AnswerScoreView | null;
  suggested_followup: string | null;
}

export interface CoverageCellView {
  cell_id: string;
  module: string;
  tier: string;
  round_assigned: number;
  status: CoverageStatus;
  question_id: string | null;
  score: number | null;
}

export interface TermHelper {
  term: string;
  meaning: string;
}

export interface ConsistencyNote {
  module: string;
  round1_verdict: string;
  round2_verdict: string;
  note: string;
}

export interface IntegrityIncidentView {
  incident_id: string;
  type: string;
  offset_seconds: number;
  duration_seconds: number;
  detail: string;
  label: string;
}

export interface JudgeExamView {
  exam_id: string;
  student: string;
  repo_url: string;
  repo_name: string;
  state: ExamState;
  paused: boolean;
  pause_reason: string;
  is_python_repo: boolean;
  pass_mark: number;
  round1_decision: Round1Decision | null;
  judge_unlock_reason: string | null;
  total_remaining_seconds: number;
  round_remaining_seconds: number;
  live_caption: string;
  active_question: JudgeQuestionGuide | null;
  coverage_cells: CoverageCellView[];
  answers: JudgeAnswerRecord[];
  term_helpers: TermHelper[];
  consistency_notes: ConsistencyNote[];
  integrity: {
    incident_count: number;
    leave_count: number;
    flagged: boolean;
    paused: boolean;
    timeline: IntegrityIncidentView[];
  };
}

export interface JudgeExamSummary {
  exam_id: string;
  student: string;
  repo_name: string;
  state: ExamState;
  paused: boolean;
  updated_at: string;
}

export interface ExamFinalReport {
  exam_id: string;
  student: string;
  repo_url: string;
  repo_name: string;
  state: ExamState;
  is_python_repo: boolean;
  round1_decision: Round1Decision | null;
  judge_unlock_reason: string | null;
  coverage_summary: string;
  coverage_cells: CoverageCellView[];
  questions: JudgeAnswerRecord[];
  consistency_notes: ConsistencyNote[];
  integrity_heading: string;
  integrity_timeline: IntegrityIncidentView[];
  fair_scoring_notice: string;
  disclaimer: string;
}

export interface HintResponse {
  exam_id: string;
  question_id: string;
  hint: string;
  hints_used: number;
  hints_remaining: number;
}
