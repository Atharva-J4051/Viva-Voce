"use client";
import { useEffect, useRef, useState } from "react";
import { api as defaultApi, IS_MOCK } from "@/lib/api";
import { ApiError, type ErrorKind } from "@/lib/errors";
import type { AnalyzeResponse, Api, Question, Report } from "@/lib/types";
import { SUPPORTED_LANGUAGES } from "@/lib/validate";
import Analysis from "./Analysis";
import CursorAura from "./CursorAura";
import ErrorNotice from "./ErrorNotice";
import Home from "./Home";
import Loading from "./Loading";
import ReportView from "./Report";
import Viva, { type Exchange } from "./Viva";

export const QUESTION_COUNT = 3;

type Screen =
  | { name: "home" }
  | { name: "loading"; url: string }
  | { name: "analysis"; analysis: AnalyzeResponse }
  | { name: "viva"; analysis: AnalyzeResponse; question: Question; number: number; isFollowUp: boolean }
  | { name: "finished"; analysis: AnalyzeResponse }
  | { name: "report"; analysis: AnalyzeResponse; report: Report };

const toErrorState = (e: unknown): { kind: ErrorKind; detail?: string } =>
  e instanceof ApiError ? { kind: e.kind, detail: e.detail } : { kind: "server" };

export default function App({ api = defaultApi, mock = IS_MOCK }: { api?: Api; mock?: boolean }) {
  const [screen, setScreen] = useState<Screen>({ name: "home" });
  const [url, setUrl] = useState("");
  const [error, setError] = useState<{ kind: ErrorKind; detail?: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [history, setHistory] = useState<Exchange[]>([]);
  const inFlight = useRef(false); // blocks duplicate requests, even on a fast double click
  const run = useRef(0); // ignores replies that arrive after the user starts over
  const appRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    window.scrollTo?.(0, 0);
  }, [screen.name]);

  async function request(work: (isCurrent: () => boolean) => Promise<void>, onFail?: () => void) {
    if (inFlight.current) return;
    inFlight.current = true;
    const id = run.current;
    const isCurrent = () => id === run.current;
    setBusy(true);
    setError(null);
    try {
      await work(isCurrent);
    } catch (e) {
      if (isCurrent()) {
        setError(toErrorState(e));
        onFail?.();
      }
    } finally {
      if (isCurrent()) {
        inFlight.current = false;
        setBusy(false);
      }
    }
  }

  function reset() {
    run.current += 1;
    inFlight.current = false;
    setBusy(false);
    setError(null);
    setHistory([]);
    setScreen({ name: "home" });
  }

  const analyze = (repoUrl: string) =>
    request(
      async (isCurrent) => {
        setScreen({ name: "loading", url: repoUrl });
        const analysis = await api.analyze(repoUrl);
        if (isCurrent()) setScreen({ name: "analysis", analysis });
      },
      () => setScreen({ name: "home" }),
    );

  const startViva = (analysis: AnalyzeResponse) =>
    request(async (isCurrent) => {
      const questionCount = analysis.total_questions ?? QUESTION_COUNT;
      const question = analysis.active_question ?? (await api.start(analysis.session_id, questionCount));
      if (!isCurrent()) return;
      setHistory([]);
      setScreen({ name: "viva", analysis, question, number: 1, isFollowUp: false });
    });

  const loadReport = (analysis: AnalyzeResponse) =>
    request(async (isCurrent) => {
      const report = await api.report(analysis.session_id);
      if (isCurrent()) setScreen({ name: "report", analysis, report });
    });

  /** Resolves true when the answer was accepted, so the textarea can be cleared. */
  async function submit(text: string) {
    if (screen.name !== "viva") return false;
    const { analysis, question, number, isFollowUp } = screen;
    let accepted = false;
    let done = false;
    await request(async (isCurrent) => {
      const answerType = question.turn_type ?? (isFollowUp ? "followup" : "main");
      const res = await api.answer(analysis.session_id, question.question_id, text, answerType);
      if (!isCurrent()) return;
      accepted = true;
      setHistory((h) => [...h, { question: question.question, answer: text,
        feedback: res.assessment.short_feedback, isFollowUp }]);
      if (res.follow_up) {
        setScreen({ name: "viva", analysis, question: res.follow_up, number, isFollowUp: true });
      } else if (res.next_question) {
        setScreen({ name: "viva", analysis, question: res.next_question, number: number + 1, isFollowUp: false });
      } else {
        done = true;
        setScreen({ name: "finished", analysis });
      }
    });
    if (done) void loadReport(analysis);
    return accepted;
  }

  const supported = (a: AnalyzeResponse) =>
    Boolean(a.active_question) ||
    (a.files.length > 0 && a.languages.some((l) => SUPPORTED_LANGUAGES.includes(l.toLowerCase())));

  return (
    <div ref={appRef} className={`app app-${screen.name === "home" ? "home" : "work"}`}>
      <CursorAura hostRef={appRef} />
      <header className="bar">
        <button className="brand" onClick={reset}>VivaVoce <span>AI</span></button>
        {screen.name === "home" ? (
          <nav aria-label="Main"><a href="#how">How it works</a><a href="#repo">Start a viva</a></nav>
        ) : (
          <button className="link" onClick={reset}>Start over</button>
        )}
      </header>
      {mock && (
        <p className="mock" role="note">
          Mock mode: the repository, questions and scores are sample data.
        </p>
      )}
      <main>
        {screen.name !== "home" && error && <ErrorNotice kind={error.kind} detail={error.detail} />}
        {screen.name === "home" && (
          <Home url={url} onUrl={setUrl} onAnalyze={analyze} busy={busy} error={error?.kind ?? null}
            errorDetail={error?.detail} onClearError={() => setError(null)} />
        )}
        {screen.name === "loading" && <Loading url={screen.url} onCancel={reset} />}
        {screen.name === "analysis" && (
          <Analysis analysis={screen.analysis} supported={supported(screen.analysis)} busy={busy}
            onStart={() => startViva(screen.analysis)} />
        )}
        {screen.name === "viva" && (
          <Viva key={screen.question.question_id} question={screen.question} number={screen.number}
            total={screen.analysis.total_questions ?? QUESTION_COUNT} isFollowUp={screen.isFollowUp} history={history} busy={busy} onSubmit={submit} />
        )}
        {screen.name === "finished" && (
          <section className="sheet narrow" aria-live="polite">
            <h1>Viva complete</h1>
            <p>{busy ? "Preparing your report…" : "Your answers are saved. The report has not loaded yet."}</p>
            {!busy && <button className="primary" onClick={() => loadReport(screen.analysis)}>Load report</button>}
          </section>
        )}
        {screen.name === "report" && (
          <ReportView report={screen.report} repoName={screen.analysis.repo_name} onRestart={reset} />
        )}
      </main>
    </div>
  );
}
