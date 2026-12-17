"use client";
import dynamic from "next/dynamic";
import { useEffect, useState, type FormEvent } from "react";
import type { ErrorKind } from "@/lib/errors";
import { createExam, createRehearsedDemoExam } from "@/lib/examApi";
import { pickSceneMode, readSceneEnv, type SceneEnv } from "@/lib/scene-mode";
import { isGithubRepoUrl } from "@/lib/validate";
import ErrorNotice from "./ErrorNotice";

const Scene3D = dynamic(() => import("./Scene3D"), { ssr: false });
const KEY = "vivavoce-3d";

interface Props {
  url: string;
  onUrl: (v: string) => void;
  onAnalyze: (url: string) => void;
  busy: boolean;
  error: ErrorKind | null;
  errorDetail?: string;
  onClearError: () => void;
}

export default function Home({ url, onUrl, onAnalyze, busy, error, errorDetail, onClearError }: Props) {
  const [invalid, setInvalid] = useState(false);
  const [examBusy, setExamBusy] = useState(false);
  const [examErr, setExamErr] = useState<string | null>(null);
  const [mode, setMode] = useState<"full" | "lite">("lite");
  const [preference, setPreference] = useState<SceneEnv["preference"]>(null);
  const [canToggle, setCanToggle] = useState(false);

  useEffect(() => {
    let saved: SceneEnv["preference"] = null;
    try {
      const v = new URLSearchParams(location.search).get("3d") ?? localStorage.getItem(KEY);
      if (v === "on" || v === "off") saved = v;
    } catch { /* storage can be blocked */ }
    setPreference(saved);
    const update = () => {
      const env = readSceneEnv(saved);
      setCanToggle(env.webgl);
      setMode(pickSceneMode(env));
    };
    update();
    window.addEventListener("resize", update);
    return () => window.removeEventListener("resize", update);
  }, [preference]);

  function toggle() {
    const next = mode === "full" ? "off" : "on";
    try {
      localStorage.setItem(KEY, next);
      history.replaceState(null, "", location.pathname);
    } catch { /* storage can be blocked */ }
    setPreference(next);
    setMode(next === "on" ? "full" : "lite");
  }

  const shown: ErrorKind | null = invalid ? "invalid_url" : error;

  function submit(e: FormEvent) {
    e.preventDefault();
    if (!isGithubRepoUrl(url)) return setInvalid(true);
    onAnalyze(url.trim());
  }

  async function startProctoredExam() {
    if (!isGithubRepoUrl(url)) return setInvalid(true);
    if (examBusy || busy) return;
    setExamBusy(true);
    setExamErr(null);
    try {
      const view = await createExam(url.trim(), "Student");
      window.location.assign(`/exam?id=${encodeURIComponent(view.exam_id)}`);
    } catch (err) {
      setExamErr(err instanceof Error ? err.message : "Could not start proctored exam.");
      setExamBusy(false);
    }
  }

  async function startDemoExam() {
    if (examBusy || busy) return;
    setExamBusy(true);
    setExamErr(null);
    try {
      const view = await createRehearsedDemoExam("Demo Candidate");
      window.location.assign(`/exam?id=${encodeURIComponent(view.exam_id)}`);
    } catch (err) {
      setExamErr(err instanceof Error ? err.message : "Could not start rehearsed demo.");
      setExamBusy(false);
    }
  }

  return (
    <div className={`hero hero-${mode}`}>
      {mode === "full" && <Scene3D allowFallback={preference !== "on"} onSlow={() => setMode("lite")} />}
      <section className="pitch">
        <h1>Can you explain the code you submitted?</h1>
        <p className="lede">
          Paste your GitHub repository. VivaVoce asks about your own functions, line by line,
          and shows you where your explanation was strong or thin.
        </p>
        <form onSubmit={submit} noValidate>
          <label htmlFor="repo">Public GitHub repository link</label>
          <div className="row">
            <input id="repo" type="url" inputMode="url" autoComplete="url" spellCheck={false}
              placeholder="https://github.com/owner/repository" value={url}
              aria-invalid={shown === "invalid_url"} aria-describedby={shown ? "repo-error" : undefined}
              onChange={(e) => { onUrl(e.target.value); setInvalid(false); onClearError(); }} />
            <button className="mark" type="submit" disabled={busy}>Analyze repository</button>
          </div>
          {shown && <ErrorNotice kind={shown} detail={invalid ? undefined : errorDetail} id="repo-error" />}
        </form>
        <p className="fine">Your code is read, never run. Python repositories are supported in this MVP.</p>
        <div className="samples" aria-label="Sample repositories">
          <span>Try an example:</span>
          {[
            ["pallets/itsdangerous", "https://github.com/pallets/itsdangerous"],
            ["pallets/click", "https://github.com/pallets/click"],
            ["psf/requests", "https://github.com/psf/requests"],
          ].map(([label, sampleUrl]) => (
            <button
              key={label}
              type="button"
              className="sample-chip"
              disabled={busy}
              onClick={() => {
                onUrl(sampleUrl);
                setInvalid(false);
                onClearError();
              }}
            >
              {label}
            </button>
          ))}
        </div>
        <div className="samples" aria-label="Exam and Judge modes">
          <span>Full 5-Feature Exam:</span>
          <button
            type="button"
            className="sample-chip"
            disabled={busy || examBusy}
            onClick={startProctoredExam}
          >
            {examBusy ? "Starting exam..." : "Start Proctored Exam"}
          </button>
          <button
            type="button"
            className="sample-chip"
            disabled={busy || examBusy}
            onClick={startDemoExam}
          >
            Try Rehearsed Demo
          </button>
          <a className="sample-chip" href="/judge">Judge Console</a>
        </div>
        {examErr && <p className="fine" role="alert">{examErr}</p>}
      </section>

      {mode === "lite" && <figure className="demo" aria-label="Example of a viva question about a highlighted line of code">
        <pre>
          <span>def withdraw(account, amount):</span>
          <span className="swipe">    if amount &gt; account.balance:</span>
          <span>        raise InsufficientFunds()</span>
          <span>    account.balance -= amount</span>
          <span>    account.save()</span>
        </pre>
        <blockquote>What happens if amount is negative?</blockquote>
        <figcaption>An example question</figcaption>
      </figure>}

      <ol className="steps" id="how">
        <li><h2>We read your code</h2><p>Important files and functions are picked out with their line numbers.</p></li>
        <li><h2>You answer three questions</h2><p>Type your answer, or dictate it. A vague answer may get one follow-up.</p></li>
        <li><h2>You get a report</h2><p>Four rubric scores, each with a reason, your transcript and the code it refers to.</p></li>
      </ol>

      {canToggle && (
        <button type="button" className="toggle3d" onClick={toggle} aria-pressed={mode === "full"}>
          3D background: {mode === "full" ? "on" : "off"}
        </button>
      )}
    </div>
  );
}
