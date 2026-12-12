import { ApiError } from "./errors";
import type {
  AnalyzeResponse,
  AnswerResponse,
  BackendActiveQuestionPayload,
  BackendCodeEvidence,
  BackendCodeReference,
  BackendSessionStateResponse,
  BackendSubmitAnswerResponse,
  BackendVivaReport,
  Evidence,
  Question,
  Report,
  Turn,
} from "./types";

export const SUPPORTED_LANGUAGES = ["python"];

export function isGithubRepoUrl(value: string): boolean {
  return /^https:\/\/github\.com\/[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})\/(?!\.{1,2}\/?$)[A-Za-z0-9._-]+\/?$/.test(value.trim());
}

/** A range is highlighted only when the line numbers agree with the snippet. */
export function hasValidRange(e: Evidence): boolean {
  if (!Number.isInteger(e.start_line) || !Number.isInteger(e.end_line)) return false;
  if (e.start_line < 1 || e.end_line < e.start_line) return false;
  if (!e.snippet) return false;
  return e.snippet.replace(/\n$/, "").split("\n").length === e.end_line - e.start_line + 1;
}

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const str = (v: unknown): v is string => typeof v === "string";
const nonEmptyStr = (v: unknown): v is string => typeof v === "string" && v.trim().length > 0;
const int = (v: unknown): v is number => typeof v === "number" && Number.isInteger(v);
const arr = (v: unknown, each: (x: unknown) => boolean): v is unknown[] => Array.isArray(v) && v.every(each);

const isBackendCodeEvidence = (v: unknown): v is BackendCodeEvidence =>
  isObj(v) &&
  nonEmptyStr(v.hotspot_id) &&
  nonEmptyStr(v.file_path) &&
  nonEmptyStr(v.symbol_name) &&
  int(v.start_line) &&
  v.start_line >= 1 &&
  int(v.end_line) &&
  v.end_line >= v.start_line &&
  nonEmptyStr(v.snippet);

const isBackendCodeReference = (v: unknown): v is BackendCodeReference =>
  isObj(v) &&
  nonEmptyStr(v.file_path) &&
  nonEmptyStr(v.symbol_name) &&
  int(v.start_line) &&
  v.start_line >= 1 &&
  int(v.end_line) &&
  v.end_line >= v.start_line;

const isBackendActiveQuestion = (v: unknown): v is BackendActiveQuestionPayload =>
  isObj(v) &&
  nonEmptyStr(v.question_id) &&
  (v.parent_question_id == null || nonEmptyStr(v.parent_question_id)) &&
  int(v.order) &&
  v.order >= 1 &&
  (v.turn_type === "main" || v.turn_type === "followup") &&
  nonEmptyStr(v.cognitive_tier) &&
  nonEmptyStr(v.prompt) &&
  isBackendCodeEvidence(v.evidence);

const isBackendSessionState = (v: unknown): v is BackendSessionStateResponse =>
  isObj(v) &&
  nonEmptyStr(v.session_id) &&
  nonEmptyStr(v.repo_url) &&
  nonEmptyStr(v.status) &&
  int(v.total_questions) &&
  v.total_questions >= 0 &&
  int(v.current_question_index) &&
  v.current_question_index >= 0 &&
  arr(v.analysis_warnings, str) &&
  (v.active_question == null || isBackendActiveQuestion(v.active_question));

const isBackendSubmitAnswer = (v: unknown): v is BackendSubmitAnswerResponse =>
  isObj(v) &&
  nonEmptyStr(v.session_id) &&
  nonEmptyStr(v.status) &&
  int(v.current_question_index) &&
  v.current_question_index >= 0 &&
  int(v.total_questions) &&
  v.total_questions >= 0 &&
  isObj(v.last_evaluation) &&
  nonEmptyStr(v.last_evaluation.question_id) &&
  (v.last_evaluation.turn_type === "main" || v.last_evaluation.turn_type === "followup") &&
  nonEmptyStr(v.last_evaluation.assessment_label) &&
  nonEmptyStr(v.last_evaluation.comprehension_summary) &&
  (v.next_question == null || isBackendActiveQuestion(v.next_question));

const isBackendReport = (v: unknown): v is BackendVivaReport =>
  isObj(v) &&
  nonEmptyStr(v.session_id) &&
  nonEmptyStr(v.repo_url) &&
  nonEmptyStr(v.overall_summary) &&
  arr(
    v.rubric,
    (r) =>
      isObj(r) &&
      nonEmptyStr(r.dimension) &&
      nonEmptyStr(r.label) &&
      int(r.score) &&
      r.score >= 0 &&
      r.score <= 4 &&
      typeof r.insufficient_evidence === "boolean" &&
      nonEmptyStr(r.rationale) &&
      arr(r.transcript_refs, str) &&
      arr(r.code_evidence, isBackendCodeReference),
  ) &&
  arr(
    v.transcript,
    (t) =>
      isObj(t) &&
      nonEmptyStr(t.question_id) &&
      int(t.order) &&
      nonEmptyStr(t.cognitive_tier) &&
      nonEmptyStr(t.question_prompt) &&
      nonEmptyStr(t.student_answer) &&
      nonEmptyStr(t.assessment_label) &&
      nonEmptyStr(t.comprehension_summary) &&
      isBackendCodeReference(t.code_evidence) &&
      (t.followup == null ||
        (isObj(t.followup) &&
          nonEmptyStr(t.followup.followup_id) &&
          nonEmptyStr(t.followup.prompt) &&
          nonEmptyStr(t.followup.student_answer) &&
          nonEmptyStr(t.followup.assessment_label) &&
          nonEmptyStr(t.followup.comprehension_summary))),
  ) &&
  arr(v.limitations, str) &&
  nonEmptyStr(v.human_review_note);

function check<T>(ok: boolean, value: unknown): T {
  if (!ok) throw new ApiError("malformed");
  return value as T;
}

export function extractRepoName(repoUrl: string): string {
  try {
    const parts = new URL(repoUrl).pathname.replace(/^\/+|\/+$/g, "").split("/");
    if (parts.length >= 2) return `${parts[0]}/${parts[1]}`;
  } catch { /* fallback below */ }
  return repoUrl;
}

export function mapBackendEvidence(ev: BackendCodeEvidence): Evidence {
  return {
    evidence_id: ev.hotspot_id,
    file_path: ev.file_path,
    symbol: ev.symbol_name,
    start_line: ev.start_line,
    end_line: ev.end_line,
    snippet: ev.snippet,
  };
}

export function mapBackendQuestion(raw: BackendActiveQuestionPayload): Question {
  return {
    question_id: raw.question_id,
    parent_question_id: raw.parent_question_id ?? null,
    order: raw.order,
    turn_type: raw.turn_type,
    tier: raw.cognitive_tier,
    question: raw.prompt,
    evidence: [mapBackendEvidence(raw.evidence)],
  };
}

export function parseAnalyze(v: unknown): AnalyzeResponse {
  const state = check<BackendSessionStateResponse>(isBackendSessionState(v), v);
  const mappedQuestion = state.active_question ? mapBackendQuestion(state.active_question) : null;
  const firstEv = state.active_question?.evidence;

  return {
    session_id: state.session_id,
    repo_name: extractRepoName(state.repo_url),
    repo_url: state.repo_url,
    status: state.status,
    total_questions: state.total_questions,
    analysis_warnings: state.analysis_warnings,
    active_question: mappedQuestion,
    languages: firstEv ? ["python"] : [],
    files: firstEv
      ? [
          {
            path: firstEv.file_path,
            language: "python",
            functions: [
              {
                name: firstEv.symbol_name,
                start_line: firstEv.start_line,
                end_line: firstEv.end_line,
              },
            ],
          },
        ]
      : [],
    hotspots: firstEv
      ? [
          {
            file_path: firstEv.file_path,
            symbol: firstEv.symbol_name,
            start_line: firstEv.start_line,
            end_line: firstEv.end_line,
            reason: `Starting hotspot (${state.total_questions} grounded question${state.total_questions === 1 ? "" : "s"} prepared)`,
          },
        ]
      : [],
  };
}

export function parseQuestion(v: unknown): Question {
  const state = check<BackendSessionStateResponse>(isBackendSessionState(v), v);
  if (!state.active_question) {
    throw new ApiError("malformed", "Session does not have an active question.");
  }
  return mapBackendQuestion(state.active_question);
}

export function parseAnswer(v: unknown): AnswerResponse {
  const res = check<BackendSubmitAnswerResponse>(isBackendSubmitAnswer(v), v);
  const mappedNext = res.next_question ? mapBackendQuestion(res.next_question) : null;
  const isFollowUp =
    mappedNext !== null &&
    (res.status === "awaiting_followup" || mappedNext.turn_type === "followup");

  return {
    status: res.status,
    current_question_index: res.current_question_index,
    total_questions: res.total_questions,
    assessment: {
      status: res.last_evaluation.assessment_label,
      short_feedback: res.last_evaluation.comprehension_summary,
    },
    follow_up: isFollowUp ? mappedNext : null,
    next_question: isFollowUp ? null : mappedNext,
  };
}

function refKey(filePath: string, symbol: string, startLine: number, endLine: number): string {
  return `${filePath}:${symbol}:${startLine}-${endLine}`;
}

export function parseReport(
  v: unknown,
  cachedEvidenceByKey: Map<string, Evidence> = new Map(),
): Report {
  const raw = check<BackendVivaReport>(isBackendReport(v), v);

  const transcript: Turn[] = [];
  const seenRefs = new Map<string, Evidence>();

  const recordRef = (ref: BackendCodeReference, fallbackId: string) => {
    const key = refKey(ref.file_path, ref.symbol_name, ref.start_line, ref.end_line);
    if (seenRefs.has(key)) return;
    const cached = cachedEvidenceByKey.get(key);
    if (cached) {
      seenRefs.set(key, cached);
      return;
    }
    seenRefs.set(key, {
      evidence_id: fallbackId,
      file_path: ref.file_path,
      symbol: ref.symbol_name,
      start_line: ref.start_line,
      end_line: ref.end_line,
      snippet: "",
    });
  };

  for (const entry of raw.transcript) {
    transcript.push({
      turn_id: entry.question_id,
      question: entry.question_prompt,
      answer: entry.student_answer,
      is_follow_up: false,
      assessment_label: entry.assessment_label,
      comprehension_summary: entry.comprehension_summary,
    });
    recordRef(
      entry.code_evidence,
      `${entry.code_evidence.file_path}:${entry.code_evidence.start_line}-${entry.code_evidence.end_line}`,
    );

    if (entry.followup) {
      transcript.push({
        turn_id: entry.followup.followup_id,
        question: entry.followup.prompt,
        answer: entry.followup.student_answer,
        is_follow_up: true,
        assessment_label: entry.followup.assessment_label,
        comprehension_summary: entry.followup.comprehension_summary,
      });
    }
  }

  const rubric = raw.rubric.map((item) => {
    for (const ref of item.code_evidence) {
      recordRef(ref, `${ref.file_path}:${ref.start_line}-${ref.end_line}`);
    }
    return {
      dimension: item.dimension,
      label: item.label,
      score: item.score,
      insufficient_evidence: item.insufficient_evidence,
      reason: item.rationale,
      transcript_turn_ids: item.transcript_refs,
      evidence_ids: item.code_evidence.map(
        (ref) => `${ref.file_path}:${ref.start_line}-${ref.end_line} (${ref.symbol_name})`,
      ),
    };
  });

  return {
    session_id: raw.session_id,
    repo_url: raw.repo_url,
    overall_summary: raw.overall_summary,
    rubric,
    transcript,
    evidence: Array.from(seenRefs.values()),
    limitations: raw.limitations,
    human_review_note: raw.human_review_note,
  };
}
