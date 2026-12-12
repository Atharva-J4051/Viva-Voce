import { ApiError } from "./errors";
import type { AnalyzeResponse, AnswerResponse, Evidence, Question, Report } from "./types";

export const SUPPORTED_LANGUAGES = ["python", "javascript", "typescript"];

export function isGithubRepoUrl(value: string): boolean {
  return /^https:\/\/github\.com\/[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})\/(?!\.{1,2}\/?$)[A-Za-z0-9._-]+\/?$/.test(value.trim());
}

/** A range is highlighted only when the line numbers agree with the snippet. */
export function hasValidRange(e: Evidence): boolean {
  if (!Number.isInteger(e.start_line) || !Number.isInteger(e.end_line)) return false;
  if (e.start_line < 1 || e.end_line < e.start_line) return false;
  return e.snippet.replace(/\n$/, "").split("\n").length === e.end_line - e.start_line + 1;
}

type Obj = Record<string, unknown>;
const isObj = (v: unknown): v is Obj => typeof v === "object" && v !== null && !Array.isArray(v);
const str = (v: unknown) => typeof v === "string";
const num = (v: unknown) => typeof v === "number" && Number.isFinite(v);
const arr = (v: unknown, each: (x: unknown) => boolean) => Array.isArray(v) && v.every(each);

const isEvidence = (v: unknown) =>
  isObj(v) && str(v.evidence_id) && str(v.file_path) && str(v.symbol) &&
  num(v.start_line) && num(v.end_line) && str(v.snippet);

const isQuestion = (v: unknown) =>
  isObj(v) && str(v.question_id) && str(v.tier) && str(v.question) && arr(v.evidence, isEvidence);

function check<T>(ok: boolean, value: unknown): T {
  if (!ok) throw new ApiError("malformed");
  return value as T;
}

export function parseAnalyze(v: unknown): AnalyzeResponse {
  return check(
    isObj(v) && str(v.session_id) && str(v.repo_name) && arr(v.languages, str) &&
      arr(v.files, (f) => isObj(f) && str(f.path) && str(f.language) &&
        arr(f.functions, (fn) => isObj(fn) && str(fn.name) && num(fn.start_line) && num(fn.end_line))) &&
      arr(v.hotspots, (h) => isObj(h) && str(h.file_path) && str(h.symbol) &&
        num(h.start_line) && num(h.end_line) && str(h.reason)),
    v,
  );
}

export function parseQuestion(v: unknown): Question {
  return check(isQuestion(v), v);
}

export function parseAnswer(v: unknown): AnswerResponse {
  return check(
    isObj(v) && isObj(v.assessment) && str(v.assessment.status) && str(v.assessment.short_feedback) &&
      (v.follow_up == null || isQuestion(v.follow_up)) &&
      (v.next_question == null || isQuestion(v.next_question)),
    v,
  );
}

export function parseReport(v: unknown): Report {
  return check(
    isObj(v) &&
      arr(v.rubric, (r) => isObj(r) && str(r.dimension) && num(r.score) && str(r.reason)) &&
      arr(v.transcript, (t) => isObj(t) && str(t.turn_id) && str(t.question) && str(t.answer)) &&
      arr(v.evidence, isEvidence) && arr(v.limitations, str),
    v,
  );
}
