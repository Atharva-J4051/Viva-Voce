import { ApiError, type ErrorKind } from "./errors";
import { createMockApi } from "./mock";
import type { Api } from "./types";
import { parseAnalyze, parseAnswer, parseQuestion, parseReport } from "./validate";

const CODES: Record<string, ErrorKind> = {
  invalid_url: "invalid_url",
  repo_unavailable: "repo_unavailable",
  clone_timeout: "timeout",
  unsupported_code: "unsupported",
};

function kindFor(status: number, body: unknown): ErrorKind {
  const b = body as { error?: { code?: string }; code?: string } | null;
  const code = b?.error?.code ?? b?.code;
  if (code && CODES[code]) return CODES[code];
  if (status === 403 || status === 404) return "repo_unavailable";
  if (status === 408 || status === 504) return "timeout";
  if (status === 415) return "unsupported";
  if (status === 400 || status === 422) return "invalid_url";
  return "server";
}

export function createHttpApi(baseUrl: string, timeoutMs = 90_000): Api {
  const root = baseUrl.replace(/\/$/, "");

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
        const kind = kindFor(res.status, data);
        // Only the analyze call can have a bad URL.
        throw new ApiError(kind === "invalid_url" && path !== "/api/analyze" ? "server" : kind);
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

  const session = (id: string) => `/api/sessions/${encodeURIComponent(id)}`;

  return {
    analyze: async (repo_url) => parseAnalyze(await call("/api/analyze", { repo_url })),
    start: async (id, question_count) => parseQuestion(await call(`${session(id)}/start`, { question_count })),
    answer: async (id, question_id, answer_text) =>
      parseAnswer(await call(`${session(id)}/answer`, { question_id, answer_text })),
    report: async (id) => parseReport(await call(`${session(id)}/report`)),
  };
}

const BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "";
export const IS_MOCK = BASE === "";
export const api: Api = IS_MOCK ? createMockApi() : createHttpApi(BASE);
