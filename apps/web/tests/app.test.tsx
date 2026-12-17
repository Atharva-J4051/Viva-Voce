import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import App from "@/components/App";
import CodeViewer from "@/components/CodeViewer";
import { createHttpApi } from "@/lib/api";
import { createMockApi } from "@/lib/mock";
import { isGithubRepoUrl } from "@/lib/validate";

const enterUrl = (url: string) => {
  fireEvent.change(screen.getByLabelText("Public GitHub repository link"), { target: { value: url } });
  fireEvent.click(screen.getByRole("button", { name: "Analyze repository" }));
};
const answer = async (text: string) => {
  fireEvent.change(await screen.findByLabelText("Your answer"), { target: { value: text } });
  fireEvent.click(screen.getByRole("button", { name: "Submit answer" }));
};

describe("URL form", () => {
  it("accepts repository links only", () => {
    expect(isGithubRepoUrl("https://github.com/octo/demo")).toBe(true);
    expect(isGithubRepoUrl("https://github.com/octo/demo.git")).toBe(true);
    for (const bad of ["github.com/octo/demo", "https://gitlab.com/a/b", "https://user:pw@github.com/a/b",
      "https://github.com/octo", "https://github.com/a/..", "https://github.com/a/b/tree/main"]) {
      expect(isGithubRepoUrl(bad), bad).toBe(false);
    }
  });

  it("shows an error and sends nothing for a bad link", () => {
    const api = createMockApi(0);
    const spy = vi.spyOn(api, "analyze");
    render(<App api={api} mock />);
    enterUrl("hello");
    expect(screen.getByRole("alert")).toHaveTextContent("not a GitHub repository link");
    expect(spy).not.toHaveBeenCalled();
  });

  it("shows the private repository error", async () => {
    render(<App api={createMockApi(0)} mock />);
    enterUrl("https://github.com/octo/private");
    expect(await screen.findByRole("alert")).toHaveTextContent("could not open that repository");
  });

  it("flags unsupported code", async () => {
    render(<App api={createMockApi(0)} mock />);
    enterUrl("https://github.com/octo/unsupported");
    expect(await screen.findByRole("alert")).toHaveTextContent("No supported code found");
    expect(screen.queryByRole("button", { name: "Start viva" })).toBeNull();
  });
});

describe("full journey", () => {
  it("goes from URL to report with one follow-up", async () => {
    render(<App api={createMockApi(0)} mock />);
    enterUrl("https://github.com/octo/demo");
    fireEvent.click(await screen.findByRole("button", { name: "Start viva" }));
    await screen.findByText("Question 1 of 3");
    await answer("It saves the user.");
    expect(await screen.findByText("Follow-up on your last answer")).toBeInTheDocument();
    expect(screen.getByText("It saves the user.")).toBeInTheDocument();
    await answer("A unique constraint is needed.");
    await screen.findByText("Question 2 of 3");
    await answer("The salt makes equal passwords hash differently.");
    await screen.findByText("Question 3 of 3");
    await answer("The finally block closes the session.");
    expect(await screen.findByText("Viva report for sample-project")).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Rubric scores" }).children).toHaveLength(4);
    expect(screen.getByText("It saves the user.")).toBeInTheDocument();
  });

  it("keeps the typed answer when submitting fails", async () => {
    const api = createMockApi(0);
    api.answer = () => Promise.reject(new Error("boom"));
    render(<App api={api} mock />);
    enterUrl("https://github.com/octo/demo");
    fireEvent.click(await screen.findByRole("button", { name: "Start viva" }));
    await answer("My careful answer");
    expect(await screen.findByRole("alert")).toHaveTextContent("server ran into a problem");
    expect(screen.getByLabelText("Your answer")).toHaveValue("My careful answer");
  });
});

describe("evidence and API errors", () => {
  const base = { evidence_id: "e", file_path: "a.py", symbol: "f", snippet: "a\nb" };

  it("highlights a matching range", () => {
    const { container } = render(<CodeViewer evidence={{ ...base, start_line: 4, end_line: 5 }} />);
    expect(container.querySelectorAll(".lit")).toHaveLength(2);
  });

  it("does not highlight a range that disagrees with the snippet", () => {
    const { container } = render(<CodeViewer evidence={{ ...base, start_line: 4, end_line: 40 }} />);
    expect(container.querySelectorAll(".lit")).toHaveLength(0);
    expect(screen.getByText(/do not match/)).toBeInTheDocument();
  });

  it("maps server replies to error kinds and preserves backend messages", async () => {
    const api = createHttpApi("http://localhost:8000");
    const reply = (body: string, status: number) =>
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body, { status })));

    reply(JSON.stringify({ error: { code: "INVALID_GITHUB_URL", message: "Bad GitHub link.", details: {} } }), 400);
    await expect(api.analyze("u")).rejects.toMatchObject({ kind: "invalid_url", detail: "Bad GitHub link." });

    reply(JSON.stringify({ error: { code: "REPO_NOT_FOUND_OR_PRIVATE", message: "Repo is private.", details: {} } }), 404);
    await expect(api.analyze("u")).rejects.toMatchObject({ kind: "repo_unavailable", detail: "Repo is private." });

    reply(JSON.stringify({ error: { code: "INSUFFICIENT_CODE_EVIDENCE", message: "Need at least 3 Python functions.", details: {} } }), 422);
    await expect(api.analyze("u")).rejects.toMatchObject({ kind: "unsupported", detail: "Need at least 3 Python functions." });

    reply(JSON.stringify({ error: { code: "INGESTION_OR_LLM_TIMEOUT", message: "Clone timed out.", details: {} } }), 504);
    await expect(api.analyze("u")).rejects.toMatchObject({ kind: "timeout", detail: "Clone timed out." });

    reply(JSON.stringify({ error: { code: "SESSION_NOT_FOUND", message: "Missing session.", details: {} } }), 404);
    await expect(api.report("s")).rejects.toMatchObject({ kind: "server", detail: "Missing session." });

    reply(JSON.stringify({ error: { code: "INVALID_SESSION_STATE", message: "Must answer follow-up first.", details: {} } }), 409);
    await expect(api.answer("s", "q_1", "ans", "main")).rejects.toMatchObject({ kind: "server", detail: "Must answer follow-up first." });

    reply("{}", 500);
    await expect(api.report("s")).rejects.toMatchObject({ kind: "server" });

    reply('{"session_id":1}', 200);
    await expect(api.analyze("u")).rejects.toMatchObject({ kind: "malformed" });

    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("down")));
    await expect(api.analyze("u")).rejects.toMatchObject({ kind: "network" });
    vi.unstubAllGlobals();
  });
});

describe("backend /api/v1 HTTP integration", () => {
  it("calls /api/v1 endpoints, sends answer_type, maps DTOs, and renders full viva UI", async () => {
    const q1Payload = {
      question_id: "q_1",
      parent_question_id: null,
      order: 1,
      turn_type: "main",
      cognitive_tier: "code_walkthrough",
      prompt: "Walk through verify_token when token is empty.",
      evidence: {
        hotspot_id: "hs_1",
        file_path: "app/auth.py",
        symbol_name: "verify_token",
        start_line: 14,
        end_line: 16,
        snippet: "def verify_token(token: str):\n    if not token:\n        raise ValueError('empty')",
      },
    };
    const q1FollowUpPayload = {
      question_id: "q_1_fu_1",
      parent_question_id: "q_1",
      order: 1,
      turn_type: "followup",
      cognitive_tier: "code_walkthrough",
      prompt: "Which exact exception is raised on line 16?",
      evidence: q1Payload.evidence,
    };
    const q2Payload = {
      question_id: "q_2",
      parent_question_id: null,
      order: 2,
      turn_type: "main",
      cognitive_tier: "design_rationale",
      prompt: "Why does save_order check items before saving?",
      evidence: {
        hotspot_id: "hs_2",
        file_path: "app/orders.py",
        symbol_name: "save_order",
        start_line: 5,
        end_line: 7,
        snippet: "def save_order(order: dict):\n    if not order:\n        return False",
      },
    };

    const requests: Array<{ url: string; method: string; body: unknown }> = [];
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      const method = init?.method ?? "GET";
      const body = init?.body ? JSON.parse(String(init.body)) : null;
      requests.push({ url, method, body });

      if (url === "http://localhost:8000/api/v1/sessions" && method === "POST") {
        return new Response(
          JSON.stringify({
            session_id: "sess-v1",
            repo_url: "https://github.com/example-team/sample-app",
            status: "in_progress",
            total_questions: 2,
            current_question_index: 0,
            analysis_warnings: ["Static parsing inspected Python files only."],
            active_question: q1Payload,
          }),
          { status: 201 },
        );
      }

      if (url === "http://localhost:8000/api/v1/sessions/sess-v1/answers" && method === "POST") {
        if (body.question_id === "q_1") {
          return new Response(
            JSON.stringify({
              session_id: "sess-v1",
              status: "awaiting_followup",
              current_question_index: 0,
              total_questions: 2,
              last_evaluation: {
                question_id: "q_1",
                turn_type: "main",
                assessment_label: "incomplete",
                comprehension_summary: "Noted empty check; missed exception type.",
              },
              next_question: q1FollowUpPayload,
            }),
            { status: 200 },
          );
        }
        if (body.question_id === "q_1_fu_1") {
          return new Response(
            JSON.stringify({
              session_id: "sess-v1",
              status: "in_progress",
              current_question_index: 1,
              total_questions: 2,
              last_evaluation: {
                question_id: "q_1_fu_1",
                turn_type: "followup",
                assessment_label: "sufficient",
                comprehension_summary: "Correctly identified ValueError.",
              },
              next_question: q2Payload,
            }),
            { status: 200 },
          );
        }
        return new Response(
          JSON.stringify({
            session_id: "sess-v1",
            status: "completed",
            current_question_index: 1,
            total_questions: 2,
            last_evaluation: {
              question_id: "q_2",
              turn_type: "main",
              assessment_label: "sufficient",
              comprehension_summary: "Explained pre-save validation.",
            },
            next_question: null,
          }),
          { status: 200 },
        );
      }

      if (url === "http://localhost:8000/api/v1/sessions/sess-v1/report" && method === "GET") {
        return new Response(
          JSON.stringify({
            session_id: "sess-v1",
            repo_url: "https://github.com/example-team/sample-app",
            generated_at: "2026-12-12T08:00:00Z",
            overall_summary: "Clear explanation of validation paths.",
            rubric: [
              {
                dimension: "conceptual_clarity",
                label: "Conceptual Clarity",
                score: 3,
                insufficient_evidence: false,
                rationale: "Explained token and order checks clearly.",
                transcript_refs: ["q_1", "q_1_fu_1", "q_2"],
                code_evidence: [{ file_path: "app/auth.py", symbol_name: "verify_token", start_line: 14, end_line: 16 }],
              },
              {
                dimension: "architectural_reasoning",
                label: "Architectural Reasoning",
                score: 3,
                insufficient_evidence: false,
                rationale: "Explained pre-persistence guard.",
                transcript_refs: ["q_2"],
                code_evidence: [{ file_path: "app/orders.py", symbol_name: "save_order", start_line: 5, end_line: 7 }],
              },
              {
                dimension: "code_comprehension",
                label: "Code Comprehension",
                score: 4,
                insufficient_evidence: false,
                rationale: "Traced execution accurately.",
                transcript_refs: ["q_1", "q_1_fu_1"],
                code_evidence: [{ file_path: "app/auth.py", symbol_name: "verify_token", start_line: 14, end_line: 16 }],
              },
              {
                dimension: "edge_case_awareness",
                label: "Edge-Case Awareness",
                score: 0,
                insufficient_evidence: true,
                rationale: "Insufficient evidence for edge cases.",
                transcript_refs: [],
                code_evidence: [],
              },
            ],
            transcript: [
              {
                question_id: "q_1",
                order: 1,
                cognitive_tier: "code_walkthrough",
                question_prompt: q1Payload.prompt,
                student_answer: "Checks empty token.",
                assessment_label: "incomplete",
                comprehension_summary: "Noted empty check.",
                code_evidence: { file_path: "app/auth.py", symbol_name: "verify_token", start_line: 14, end_line: 16 },
                followup: {
                  followup_id: "q_1_fu_1",
                  prompt: q1FollowUpPayload.prompt,
                  student_answer: "Raises ValueError.",
                  assessment_label: "sufficient",
                  comprehension_summary: "Identified ValueError.",
                },
              },
              {
                question_id: "q_2",
                order: 2,
                cognitive_tier: "design_rationale",
                question_prompt: q2Payload.prompt,
                student_answer: "Avoids saving empty orders.",
                assessment_label: "sufficient",
                comprehension_summary: "Clear.",
                code_evidence: { file_path: "app/orders.py", symbol_name: "save_order", start_line: 5, end_line: 7 },
                followup: null,
              },
            ],
            limitations: ["Only Python files were analyzed."],
            human_review_note: "Requires human instructor review.",
          }),
          { status: 200 },
        );
      }

      if (url === "http://localhost:8000/api/v1/sessions/sess-v1" && method === "GET") {
        return new Response(
          JSON.stringify({
            session_id: "sess-v1",
            repo_url: "https://github.com/example-team/sample-app",
            status: "in_progress",
            total_questions: 2,
            current_question_index: 0,
            analysis_warnings: [],
            active_question: q1Payload,
          }),
          { status: 200 },
        );
      }

      return new Response("{}", { status: 404 });
    });

    vi.stubGlobal("fetch", fetchMock);
    try {
      const httpApi = createHttpApi("http://localhost:8000");

      // Direct GET /api/v1/sessions/{id} test via api.start
      const fetchedQ1 = await httpApi.start("sess-v1", 3);
      expect(fetchedQ1.question_id).toBe("q_1");
      expect(fetchedQ1.turn_type).toBe("main");

      render(<App api={httpApi} mock={false} />);
      enterUrl("https://github.com/example-team/sample-app");

      expect(await screen.findByRole("heading", { level: 1, name: "example-team/sample-app" })).toBeInTheDocument();
      expect(screen.getByText("Viva session ready")).toBeInTheDocument();

      fireEvent.click(screen.getByRole("button", { name: "Start viva" }));
      await screen.findByText("Question 1 of 2");
      expect(screen.getByText(q1Payload.prompt)).toBeInTheDocument();

      await answer("Checks empty token.");
      expect(await screen.findByText("Follow-up on your last answer")).toBeInTheDocument();

      await answer("Raises ValueError.");
      await screen.findByText("Question 2 of 2");

      await answer("Avoids saving empty orders.");
      expect(await screen.findByText("Viva report for example-team/sample-app")).toBeInTheDocument();
      expect(screen.getByText("Clear explanation of validation paths.")).toBeInTheDocument();
      expect(screen.getByText("Requires human instructor review.")).toBeInTheDocument();
      expect(screen.getByText("Raises ValueError.")).toBeInTheDocument();

      // Verify exact backend request payloads including answer_type
      const answerCalls = requests.filter((r) => r.url.endsWith("/answers"));
      expect(answerCalls.map((c) => c.body)).toEqual([
        { question_id: "q_1", answer_type: "main", answer_text: "Checks empty token.", input_mode: "typed" },
        { question_id: "q_1_fu_1", answer_type: "followup", answer_text: "Raises ValueError.", input_mode: "typed" },
        { question_id: "q_2", answer_type: "main", answer_text: "Avoids saving empty orders.", input_mode: "typed" },
      ]);
    } finally {
      vi.unstubAllGlobals();
    }
  });

  it("disables mock mode when NEXT_PUBLIC_API_BASE_URL is configured", async () => {
    const prev = process.env.NEXT_PUBLIC_API_BASE_URL;
    process.env.NEXT_PUBLIC_API_BASE_URL = "http://localhost:8000";
    vi.resetModules();
    try {
      const apiMod = await import("@/lib/api");
      expect(apiMod.IS_MOCK).toBe(false);
    } finally {
      if (prev === undefined) delete process.env.NEXT_PUBLIC_API_BASE_URL;
      else process.env.NEXT_PUBLIC_API_BASE_URL = prev;
      vi.resetModules();
    }
  });

  it("populates the repository input when clicking a sample chip and offers Print / Save PDF on report", async () => {
    const api = createMockApi();
    render(<App api={api} mock={false} />);

    fireEvent.click(screen.getByRole("button", { name: "pallets/itsdangerous" }));
    expect(screen.getByLabelText("Public GitHub repository link")).toHaveValue(
      "https://github.com/pallets/itsdangerous",
    );

    const printSpy = vi.spyOn(window, "print").mockImplementation(() => {});
    try {
      fireEvent.click(screen.getByRole("button", { name: "Analyze repository" }));
      fireEvent.click(await screen.findByRole("button", { name: "Start viva" }));
      await answer(
        "It strips and lowercases the email, checks if an existing user matches, hashes the password, and commits.",
      );
      await screen.findByText("Question 2 of 3");
      await answer(
        "The bcrypt salt prevents rainbow table attacks and lowering rounds makes hashing faster to brute force.",
      );
      await screen.findByText("Question 3 of 3");
      await answer(
        "Because yield is inside try/finally, db.close runs even if an exception occurs during the request.",
      );
      const printBtn = await screen.findByRole("button", { name: "Print / Save PDF" });
      fireEvent.click(printBtn);
      expect(printSpy).toHaveBeenCalledTimes(1);
    } finally {
      printSpy.mockRestore();
    }
  });
});
