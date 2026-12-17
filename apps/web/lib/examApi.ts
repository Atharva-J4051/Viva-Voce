import type {
  ExamFinalReport,
  HintResponse,
  JudgeExamSummary,
  JudgeExamView,
  StudentExamView,
} from "./examTypes";

function resolveBaseUrl(): string {
  const raw = (process.env.NEXT_PUBLIC_API_BASE_URL || "").trim().replace(/\/+$/, "");
  return raw;
}

export class ExamApiError extends Error {
  readonly code: string;
  readonly status: number;

  constructor(code: string, message: string, status: number) {
    super(message);
    this.name = "ExamApiError";
    this.code = code;
    this.status = status;
  }
}

async function requestJson<T>(
  path: string,
  options?: RequestInit,
  timeoutMs = 60_000,
): Promise<T> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const url = `${resolveBaseUrl()}${path}`;
  try {
    const response = await fetch(url, {
      ...options,
      signal: controller.signal,
    });
    const text = await response.text();
    let parsed: Record<string, unknown> | null = null;
    try {
      parsed = text ? (JSON.parse(text) as Record<string, unknown>) : null;
    } catch {
      parsed = null;
    }
    if (!response.ok) {
      const errObj =
        parsed && typeof parsed.error === "object" && parsed.error !== null
          ? (parsed.error as Record<string, unknown>)
          : null;
      const code =
        typeof errObj?.code === "string" ? errObj.code : `HTTP_${response.status}`;
      const message =
        typeof errObj?.message === "string"
          ? errObj.message
          : `Request failed with status ${response.status}.`;
      throw new ExamApiError(code, message, response.status);
    }
    return parsed as T;
  } catch (err) {
    if (err instanceof ExamApiError) throw err;
    if (err instanceof Error && err.name === "AbortError") {
      throw new ExamApiError("TIMEOUT", "Request timed out. Please retry.", 504);
    }
    throw new ExamApiError(
      "NETWORK_ERROR",
      err instanceof Error ? err.message : "Could not reach the exam server.",
      0,
    );
  } finally {
    clearTimeout(timer);
  }
}

export function getOrCreateTabId(examId: string): string {
  if (typeof window === "undefined") return "server-tab";
  const key = `vivavoce_tab_${examId}`;
  const existing = window.sessionStorage.getItem(key);
  if (existing) return existing;
  const created =
    typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
      ? crypto.randomUUID()
      : `tab-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
  window.sessionStorage.setItem(key, created);
  return created;
}

// --- Student endpoints ---

export function createExam(
  githubUrl: string,
  studentName = "Student",
): Promise<StudentExamView> {
  return requestJson<StudentExamView>("/api/v1/exams", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ github_url: githubUrl, student_name: studentName }),
  });
}

export function createRehearsedDemoExam(
  studentName = "Candidate Demo",
): Promise<StudentExamView> {
  return requestJson<StudentExamView>("/api/v1/exams/demo-rehearsed", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ student_name: studentName }),
  });
}

export function getStudentExam(
  examId: string,
  tabId?: string,
): Promise<StudentExamView> {
  const qs = tabId ? `?tab_id=${encodeURIComponent(tabId)}` : "";
  return requestJson<StudentExamView>(
    `/api/v1/exams/${encodeURIComponent(examId)}${qs}`,
  );
}

export function submitConsent(
  examId: string,
  params: {
    consent_accepted: boolean;
    fullscreen_entered: boolean;
    fullscreen_supported?: boolean;
    mic_tested: boolean;
    tab_id: string;
  },
): Promise<StudentExamView> {
  return requestJson<StudentExamView>(
    `/api/v1/exams/${encodeURIComponent(examId)}/consent`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
    },
  );
}

export function enterRound2(
  examId: string,
  tabId: string,
): Promise<StudentExamView> {
  return requestJson<StudentExamView>(
    `/api/v1/exams/${encodeURIComponent(examId)}/enter-round2`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tab_id: tabId }),
    },
  );
}

export function submitTypedAnswer(
  examId: string,
  params: {
    question_id: string;
    answer_text: string;
    mode?: string;
    tab_id?: string;
  },
): Promise<StudentExamView> {
  return requestJson<StudentExamView>(
    `/api/v1/exams/${encodeURIComponent(examId)}/answers`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
    },
  );
}

export function submitAudioAnswer(
  examId: string,
  params: {
    question_id: string;
    audioBlob: Blob;
    filename?: string;
    tab_id?: string;
  },
): Promise<StudentExamView> {
  const form = new FormData();
  form.append("question_id", params.question_id);
  if (params.tab_id) form.append("tab_id", params.tab_id);
  form.append(
    "file",
    params.audioBlob,
    params.filename || "answer.webm",
  );
  return requestJson<StudentExamView>(
    `/api/v1/exams/${encodeURIComponent(examId)}/audio`,
    {
      method: "POST",
      body: form,
    },
  );
}

export function applyCorrections(
  examId: string,
  answerId: string,
  params: { accepted_suggestion_ids: string[]; tab_id?: string },
): Promise<StudentExamView> {
  return requestJson<StudentExamView>(
    `/api/v1/exams/${encodeURIComponent(examId)}/answers/${encodeURIComponent(answerId)}/corrections`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
    },
  );
}

export function requestHint(
  examId: string,
  questionId: string,
  tabId?: string,
): Promise<HintResponse> {
  return requestJson<HintResponse>(
    `/api/v1/exams/${encodeURIComponent(examId)}/hint`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question_id: questionId, tab_id: tabId }),
    },
  );
}

export function reportIncident(
  examId: string,
  params: {
    type: string;
    duration_seconds?: number;
    detail?: string;
    tab_id?: string;
  },
): Promise<StudentExamView> {
  return requestJson<StudentExamView>(
    `/api/v1/exams/${encodeURIComponent(examId)}/incidents`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(params),
    },
  );
}

export function sendHeartbeat(
  examId: string,
  tabId: string,
  liveCaption?: string,
): Promise<StudentExamView> {
  return requestJson<StudentExamView>(
    `/api/v1/exams/${encodeURIComponent(examId)}/heartbeat`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tab_id: tabId, live_caption: liveCaption ?? null }),
    },
  );
}

export function getStudentFinalReport(examId: string): Promise<ExamFinalReport> {
  return requestJson<ExamFinalReport>(
    `/api/v1/exams/${encodeURIComponent(examId)}/report`,
  );
}

// --- Judge endpoints (PIN header required) ---

export function authenticateJudge(pin: string): Promise<{ authenticated: boolean }> {
  return requestJson<{ authenticated: boolean }>("/api/v1/judge/auth", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ pin }),
  });
}

export function listJudgeExams(pin: string): Promise<{ exams: JudgeExamSummary[] }> {
  return requestJson<{ exams: JudgeExamSummary[] }>("/api/v1/judge/exams", {
    headers: { "X-Judge-Pin": pin },
  });
}

export function getJudgeExamView(
  examId: string,
  pin: string,
): Promise<JudgeExamView> {
  return requestJson<JudgeExamView>(
    `/api/v1/judge/exams/${encodeURIComponent(examId)}`,
    { headers: { "X-Judge-Pin": pin } },
  );
}

export function judgeOverrideScore(
  examId: string,
  pin: string,
  params: { answer_id: string; judge_total: number; judge_reason: string },
): Promise<JudgeExamView> {
  return requestJson<JudgeExamView>(
    `/api/v1/judge/exams/${encodeURIComponent(examId)}/override`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Judge-Pin": pin },
      body: JSON.stringify(params),
    },
  );
}

export function judgeUnlockRound2(
  examId: string,
  pin: string,
  reason: string,
): Promise<JudgeExamView> {
  return requestJson<JudgeExamView>(
    `/api/v1/judge/exams/${encodeURIComponent(examId)}/unlock-round2`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Judge-Pin": pin },
      body: JSON.stringify({ reason }),
    },
  );
}

export function judgeUnpauseExam(
  examId: string,
  pin: string,
  reason = "Judge resumed session",
): Promise<JudgeExamView> {
  return requestJson<JudgeExamView>(
    `/api/v1/judge/exams/${encodeURIComponent(examId)}/unpause`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Judge-Pin": pin },
      body: JSON.stringify({ reason }),
    },
  );
}

export function judgeSendFollowup(
  examId: string,
  pin: string,
  params: { question_id: string; prompt: string },
): Promise<JudgeExamView> {
  return requestJson<JudgeExamView>(
    `/api/v1/judge/exams/${encodeURIComponent(examId)}/follow-up`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Judge-Pin": pin },
      body: JSON.stringify(params),
    },
  );
}

export function judgeFinalizeExam(
  examId: string,
  pin: string,
): Promise<ExamFinalReport> {
  return requestJson<ExamFinalReport>(
    `/api/v1/judge/exams/${encodeURIComponent(examId)}/finalize`,
    {
      method: "POST",
      headers: { "X-Judge-Pin": pin },
    },
  );
}

export function getJudgeFinalReport(
  examId: string,
  pin: string,
): Promise<ExamFinalReport> {
  return requestJson<ExamFinalReport>(
    `/api/v1/judge/exams/${encodeURIComponent(examId)}/report`,
    { headers: { "X-Judge-Pin": pin } },
  );
}
