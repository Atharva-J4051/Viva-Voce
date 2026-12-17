import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ExamFinalReport } from "../components/exam/ExamFinalReport";
import { IntegrityGuard } from "../components/exam/IntegrityGuard";
import { Round1Stage } from "../components/exam/Round1Stage";
import type { ExamFinalReport as ReportType, StudentExamView } from "../lib/examTypes";

function makeStudentView(overrides: Partial<StudentExamView> = {}): StudentExamView {
  return {
    exam_id: "exam-test-1",
    student: "Aryan",
    repo_url: "https://github.com/example/shop",
    repo_name: "example/shop",
    state: "round1",
    paused: false,
    pause_reason: "",
    is_python_repo: true,
    is_rehearsed_demo: false,
    files_read_count: 3,
    functions_found_count: 5,
    facts_extracted_count: 14,
    warnings: [],
    modules: ["checkout.py:checkout"],
    total_time_seconds: 720,
    round_time_seconds: 360,
    total_remaining_seconds: 700,
    round_remaining_seconds: 340,
    round1_status: null,
    active_question: {
      question_id: "q1",
      round: 1,
      module: "checkout.py:checkout",
      function_name: "checkout",
      tier: "code_walkthrough",
      text: "Walk through checkout.",
      file: "checkout.py",
      start: 1,
      end: 6,
      snippet: "def checkout(cart, user):\n  if not user.verified:\n    raise PermissionError()",
      is_followup: false,
      hints_used: 0,
      revealed_hints: [],
      hints_remaining: 2,
    },
    incident_count: 0,
    leave_count: 0,
    integrity_warning: null,
    fair_scoring_notice: "Your accent, grammar and pauses are not scored.",
    fact_checking_available: true,
    ...overrides,
  };
}

describe("Round 2 Exam UI components", () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it("shows Round 1 gate status without leaking numeric scores", () => {
    const view = makeStudentView({
      state: "not_passed",
      round1_status: "not_passed",
      active_question: null,
    });
    render(
      <Round1Stage
        exam={view}
        tabId="tab-1"
        micPromptActiveRef={{ current: false }}
        onExamUpdate={vi.fn()}
      />,
    );

    expect(screen.getByText("Not passed")).toBeInTheDocument();
    expect(screen.queryByText(/\/10/i)).not.toBeInTheDocument();
  });

  it("shows Continue to Round 2 when Round 1 passed", () => {
    const view = makeStudentView({
      state: "round1",
      round1_status: "passed",
      active_question: null,
    });
    render(
      <Round1Stage
        exam={view}
        tabId="tab-1"
        micPromptActiveRef={{ current: false }}
        onExamUpdate={vi.fn()}
      />,
    );

    expect(
      screen.getByRole("button", { name: /Continue to Round 2/i }),
    ).toBeInTheDocument();
    expect(screen.queryByText(/\/10/i)).not.toBeInTheDocument();
  });

  it("locks exam on blur/tab leave and shows paste warning on paste attempt", async () => {
    const view = makeStudentView();
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      text: async () => JSON.stringify({ ...view, leave_count: 1 }),
    });
    vi.stubGlobal("fetch", fetchMock);

    render(
      <IntegrityGuard
        exam={view}
        tabId="tab-1"
        micPromptActiveRef={{ current: false }}
        onExamUpdate={vi.fn()}
        onTabConflict={vi.fn()}
      >
        <Round1Stage
          exam={view}
          tabId="tab-1"
          micPromptActiveRef={{ current: false }}
          onExamUpdate={vi.fn()}
        />
      </IntegrityGuard>,
    );

    // Switch to typed mode and attempt paste
    fireEvent.click(screen.getByRole("button", { name: /Type instead/i }));
    const box = screen.getByLabelText(/Your answer/i);
    fireEvent.paste(box);

    expect(
      screen.getAllByText(/Paste is turned off during the exam/i).length,
    ).toBeGreaterThanOrEqual(1);

    // Simulate leaving window
    fireEvent(window, new Event("blur"));
    await waitFor(() => {
      expect(screen.getByRole("button", { name: "Return to exam" })).toBeInTheDocument();
    });
  });

  it("renders final PDF report with coverage summary, claim table, overrides, and disclaimer", () => {
    const report: ReportType = {
      exam_id: "exam-test-1",
      student: "Aryan",
      repo_url: "https://github.com/example/shop",
      repo_name: "example/shop",
      state: "finalized",
      is_python_repo: true,
      round1_decision: "passed",
      judge_unlock_reason: null,
      coverage_summary: "4 of 5 hotspots examined",
      coverage_cells: [],
      questions: [
        {
          answer_id: "ans-1",
          question_id: "q1",
          round: 1,
          module: "checkout.py:checkout",
          function_name: "checkout",
          question_text: "Walk through checkout.",
          file: "checkout.py",
          start: 1,
          end: 6,
          snippet: "def checkout(): pass",
          mode: "typed",
          raw_text: "It raises PermissionError and calls Postgres",
          final_text: "It raises PermissionError and calls Postgres",
          stt_quality: "ok",
          hints_used: 0,
          status: "scored",
          claims: [
            {
              text: "raises PermissionError",
              predicate: "raises",
              verdict: "supported",
              matched_fact_id: "f1",
              reason: "Matched line 3",
            },
            {
              text: "calls Postgres",
              predicate: "calls",
              verdict: "contradicted",
              matched_fact_id: null,
              reason: "No Postgres call in AST",
            },
          ],
          score: {
            correctness: 2.0,
            completeness: 2.0,
            consistency: 2.0,
            depth: 1.0,
            hint_penalty: 0,
            ai_total: 7.0,
            traffic_light: "amber",
            needs_human_review: false,
            review_reason: "",
            judge_total: 8.0,
            judge_reason: "Good edge reasoning",
            effective_total: 8.0,
            rubric_note: "AI judgements are weighted.",
          },
          suggested_followup: null,
        },
      ],
      consistency_notes: [],
      integrity_heading: "Context, not proof",
      integrity_timeline: [
        {
          incident_id: "inc-1",
          type: "tab_leave",
          offset_seconds: 12,
          duration_seconds: 3,
          detail: "tab_leave",
          label: "00:12, left the exam for 3 seconds",
        },
      ],
      fair_scoring_notice: "Your accent, grammar and pauses are not scored.",
      disclaimer: "This report checks comprehension. It does not prove who wrote the code.",
    };

    render(<ExamFinalReport report={report} />);

    expect(screen.getAllByText(/4 of 5 hotspots examined/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/supported/i)).toBeInTheDocument();
    expect(screen.getByText(/contradicted/i)).toBeInTheDocument();
    expect(screen.getByText(/Good edge reasoning/i)).toBeInTheDocument();
    expect(screen.getByText(/Context, not proof/i)).toBeInTheDocument();
    expect(
      screen.getByText("This report checks comprehension. It does not prove who wrote the code."),
    ).toBeInTheDocument();
  });
});
