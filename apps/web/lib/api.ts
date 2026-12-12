import { ApiError, type ErrorKind } from "./errors";
import { createMockApi } from "./mock";
import type { Api, BackendAnswerType, Evidence, Question } from "./types";
import { parseAnalyze, parseAnswer, parseQuestion, parseReport } from "./validate";

const CODES: Record<string, ErrorKind> = {
  // Backend ErrorResponse codes (backend/app/schemas/api.py + routes.py + ingestion/errors.py)
  INVALID_GITHUB_URL: "invalid_url",
  INGESTION_SECURITY_ERROR: "invalid_url",
  REPO_NOT_FOUND_OR_PRIVATE: "repo_unavailable",
  REPO_CLONE_FAILED: "repo_unavailable",
  INGESTION_OR_LLM_TIMEOUT: "timeout",
  INSUFFICIENT_CODE_EVIDENCE: "unsupported",
  REPO_TOO_LARGE: "unsupported",
  SESSION_NOT_FOUND: "server",
  INVALID_SESSION_STATE: "server",
  REPORT_NOT_READY: "server",
  SESSION_INITIALIZATION_FAILED: "server",
  VALIDATION_ERROR: "server",
  LLM_OUTPUT_INVALID: "server",
  INTERNAL_SERVER_ERROR: "server",
  // Legacy / mock codes
  invalid_url: "invalid_url",
  repo_unavailable: "repo_unavailable",
  clone_timeout: "timeout",
  unsupported_code: "unsupported",
};

interface ParsedErrorBody {
  kind: ErrorKind;
  detail?: string;
  code?: string;
}

function classifyError(status: number, body: unknown, path: string): ParsedErrorBody {
  const b = body as { error?: { code?: string; message?: string }; code?: string; message?: string } | null;
  const code = b?.error?.code ?? b?.code;
  const detail = typeof b?.error?.message === "string"
    ? b.error.message
    : typeof b?.message === "string"
      ? b.message
      : undefined;

  if (code && CODES[code]) {
    return { kind: CODES[code], detail, code };
  }
  if (status === 404) {
    const isSessionCreate = path === "/api/v1/sessions" || path === "/api/analyze";
    return { kind: isSessionCreate ? "repo_unavailable" : "server", detail, code };
  }
  if (status === 403) return { kind: "repo_unavailable", detail, code };
  if (status === 408 || status === 504) return { kind: "timeout", detail, code };
  if (status === 413 || status === 415) return { kind: "unsupported", detail, code };
  if (status === 400 || status === 422) {
    const isSessionCreate = path === "/api/v1/sessions" || path === "/api/analyze";
    return { kind: isSessionCreate ? "invalid_url" : "server", detail, code };
  }
  return { kind: "server", detail, code };
}

function inferAnswerType(questionId: string, explicit?: BackendAnswerType): BackendAnswerType {
  if (explicit === "main" || explicit === "followup") return explicit;
  return /_fu_\d+$/.test(questionId.trim()) ? "followup" : "main";
}

export function createHttpApi(baseUrl: string, timeoutMs = 90_000): Api {
  const root = baseUrl.replace(/\/$/, "");
  const sessionEvidenceCache = new Map<string, Map<string, Evidence>>();

  function cacheQuestionEvidence(sessionId: string, q: Question | null | undefined) {
    if (!q) return;
    let store = sessionEvidenceCache.get(sessionId);
    if (!store) {
      store = new Map<string, Evidence>();
      sessionEvidenceCache.set(sessionId, store);
    }
    for (const ev of q.evidence) {
      store.set(`${ev.file_path}:${ev.symbol}:${ev.start_line}-${ev.end_line}`, ev);
    }
  }

  async function call(path: string, body?: unknown): Promise<unknown> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), timeoutMs);
    try {
      const res = await fetch(root + path, {
        method: body === undefined ? "GET" : "POST",
        headers: body === undefined ? undefined : { "Content-Type": "application/json" },
        body: body === undefined ? undefined : JSON.stringify(body),
        signal: controller.signal,
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        const mapped = classifyError(res.status, data, path);
        throw new ApiError(mapped.kind, mapped.detail, mapped.code);
      }
      if (data === null) throw new ApiError("malformed");
      return data;
    } catch (err) {
      if (err instanceof ApiError) throw err;
      throw new ApiError(controller.signal.aborted ? "timeout" : "network");
    } finally {
      clearTimeout(timer);
    }
  }

  const sessionPath = (id: string) => `/api/v1/sessions/${encodeURIComponent(id)}`;

  return {
    analyze: async (repoUrl) => {
      const parsed = parseAnalyze(await call("/api/v1/sessions", { github_url: repoUrl }));
      cacheQuestionEvidence(parsed.session_id, parsed.active_question);
      return parsed;
    },
    start: async (sessionId) => {
      const question = parseQuestion(await call(sessionPath(sessionId)));
      cacheQuestionEvidence(sessionId, question);
      return question;
    },
    answer: async (sessionId, questionId, answerText, answerType) => {
      const parsed = parseAnswer(
        await call(`${sessionPath(sessionId)}/answers`, {
          question_id: questionId,
          answer_type: inferAnswerType(questionId, answerType),
          answer_text: answerText,
          input_mode: "typed",
        }),
      );
      cacheQuestionEvidence(sessionId, parsed.follow_up);
      cacheQuestionEvidence(sessionId, parsed.next_question);
      return parsed;
    },
    report: async (sessionId) => {
      const cached = sessionEvidenceCache.get(sessionId) ?? new Map<string, Evidence>();
      return parseReport(await call(`${sessionPath(sessionId)}/report`), cached);
    },
  };
}

const BASE = (process.env.NEXT_PUBLIC_API_BASE_URL ?? "").trim();
export const IS_MOCK = BASE === "";
export const api: Api = IS_MOCK ? createMockApi() : createHttpApi(BASE);
