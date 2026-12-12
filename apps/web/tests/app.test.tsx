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

  it("maps server replies to error kinds", async () => {
    const api = createHttpApi("http://x");
    const reply = (body: string, status: number) =>
      vi.stubGlobal("fetch", vi.fn().mockResolvedValue(new Response(body, { status })));
    reply("{}", 404);
    await expect(api.analyze("u")).rejects.toMatchObject({ kind: "repo_unavailable" });
    reply("{}", 500);
    await expect(api.report("s")).rejects.toMatchObject({ kind: "server" });
    reply('{"session_id":1}', 200);
    await expect(api.analyze("u")).rejects.toMatchObject({ kind: "malformed" });
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("down")));
    await expect(api.analyze("u")).rejects.toMatchObject({ kind: "network" });
    vi.unstubAllGlobals();
  });
});
