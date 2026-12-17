"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import {
  createRehearsedDemoExam,
  getOrCreateTabId,
  getStudentExam,
  getStudentFinalReport,
  submitConsent,
} from "../../lib/examApi";
import type { ExamFinalReport as ExamFinalReportType, StudentExamView } from "../../lib/examTypes";
import { ExamFinalReport } from "./ExamFinalReport";
import { IntegrityGuard } from "./IntegrityGuard";
import { Round1Stage } from "./Round1Stage";
import { Round2TeacherStage } from "./Round2TeacherStage";

function formatClock(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

interface ExamRoomProps {
  examId?: string;
  autoDemo?: boolean;
  initialSplit?: boolean;
}

export function ExamRoom({ examId: initialId, autoDemo, initialSplit = false }: ExamRoomProps) {
  const [exam, setExam] = useState<StudentExamView | null>(null);
  const [splitView, setSplitView] = useState(initialSplit);
  const [report, setReport] = useState<ExamFinalReportType | null>(null);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [tabConflict, setTabConflict] = useState<string | null>(null);

  // Ready check state
  const [consentChecked, setConsentChecked] = useState(false);
  const [micTested, setMicTested] = useState(false);
  const [micLevel, setMicLevel] = useState(0);
  const [micStatus, setMicStatus] = useState<string>("Not tested yet");
  const [entering, setEntering] = useState(false);

  const [liveCaption, setLiveCaption] = useState<string>("");
  const micPromptActiveRef = useRef(false);

  const tabId = exam ? getOrCreateTabId(exam.exam_id) : "pending-tab";

  // Initial load or rehearsed demo bootstrap
  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      setErrorMsg(null);
      try {
        if (initialId) {
          const tid = getOrCreateTabId(initialId);
          const data = await getStudentExam(initialId, tid);
          if (!cancelled) {
            setExam(data);
            if (data.state === "finalized") {
              const rep = await getStudentFinalReport(initialId);
              if (!cancelled) setReport(rep);
            }
          }
        } else if (autoDemo) {
          const data = await createRehearsedDemoExam("Demo Candidate");
          if (!cancelled) setExam(data);
        } else {
          setErrorMsg("No exam session ID provided.");
        }
      } catch (err) {
        if (!cancelled) {
          setErrorMsg(
            err instanceof Error ? err.message : "Could not load exam session.",
          );
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    load();
    return () => {
      cancelled = true;
    };
  }, [autoDemo, initialId]);

  const handleMicTest = useCallback(async () => {
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      setMicStatus("No microphone API in browser — typed fallback ready.");
      setMicTested(true);
      return;
    }
    micPromptActiveRef.current = true;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      micPromptActiveRef.current = false;
      setMicStatus("Microphone active");
      setMicTested(true);

      const AudioCtx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext })
          .webkitAudioContext;
      if (AudioCtx) {
        const ctx = new AudioCtx();
        const src = ctx.createMediaStreamSource(stream);
        const analyser = ctx.createAnalyser();
        analyser.fftSize = 128;
        src.connect(analyser);
        const buf = new Uint8Array(analyser.frequencyBinCount);
        let ticks = 0;
        const sample = () => {
          analyser.getByteFrequencyData(buf);
          const avg = buf.reduce((a, b) => a + b, 0) / (buf.length || 1) / 255;
          setMicLevel(Math.min(100, Math.round(avg * 220)));
          ticks += 1;
          if (ticks < 40) {
            requestAnimationFrame(sample);
          } else {
            stream.getTracks().forEach((t) => t.stop());
            ctx.close().catch(() => {});
          }
        };
        requestAnimationFrame(sample);
      } else {
        stream.getTracks().forEach((t) => t.stop());
      }
    } catch {
      micPromptActiveRef.current = false;
      setMicStatus("Microphone blocked — you can still use typed answers.");
      setMicTested(true);
    }
  }, []);

  const handleEnterExamRoom = async () => {
    if (!exam || !consentChecked || entering) return;
    setEntering(true);
    setErrorMsg(null);
    let fullscreenOk = Boolean(
      typeof document !== "undefined" && document.fullscreenElement,
    );
    let fullscreenSupported = Boolean(
      typeof document !== "undefined" &&
        typeof document.documentElement.requestFullscreen === "function" &&
        document.fullscreenEnabled !== false,
    );
    if (!fullscreenOk && fullscreenSupported) {
      try {
        await Promise.race([
          document.documentElement.requestFullscreen(),
          new Promise<never>((_, reject) =>
            window.setTimeout(
              () => reject(new Error("Fullscreen request timed out.")),
              700,
            ),
          ),
        ]);
        fullscreenOk = Boolean(document.fullscreenElement);
        if (!fullscreenOk) fullscreenSupported = false;
      } catch {
        fullscreenOk = Boolean(document.fullscreenElement);
        if (!fullscreenOk) fullscreenSupported = false;
      }
    }
    try {
      const tid = getOrCreateTabId(exam.exam_id);
      const updated = await submitConsent(exam.exam_id, {
        consent_accepted: true,
        fullscreen_entered: fullscreenOk,
        fullscreen_supported: fullscreenSupported,
        mic_tested: micTested,
        tab_id: tid,
      });
      setExam(updated);
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : "Could not start the exam session.",
      );
    } finally {
      setEntering(false);
    }
  };

  if (loading) {
    return (
      <main className="exam-loading-screen">
        <p>Preparing examination room...</p>
      </main>
    );
  }

  if (tabConflict) {
    return (
      <main className="exam-lock-screen" role="alert">
        <div className="exam-lock-card">
          <span className="exam-pill-red">Single-tab lock</span>
          <h1>Exam already open elsewhere</h1>
          <p>{tabConflict}</p>
          <Link href="/" className="exam-secondary-btn">
            Return to start
          </Link>
        </div>
      </main>
    );
  }

  if (!exam) {
    return (
      <main className="exam-loading-screen">
        <div className="exam-center-card">
          <h1>Could not open exam</h1>
          <p className="exam-inline-err">{errorMsg || "Session missing."}</p>
          <Link href="/" className="exam-primary-btn">
            Back to start screen
          </Link>
        </div>
      </main>
    );
  }

  if (report || exam.state === "finalized") {
    if (report) {
      return <ExamFinalReport report={report} />;
    }
    return (
      <main className="exam-loading-screen">
        <div className="exam-center-card">
          <h1>Exam finalized</h1>
          <button
            type="button"
            className="exam-primary-btn"
            onClick={async () => {
              const rep = await getStudentFinalReport(exam.exam_id);
              setReport(rep);
            }}
          >
            Load final report
          </button>
        </div>
      </main>
    );
  }

  const isReadyScreen =
    exam.state === "ready" ||
    exam.state === "created" ||
    exam.state === "analyzing" ||
    exam.state === "consented";

  if (isReadyScreen) {
    return (
      <main className="ready-page">
        <div className="ready-card">
          <div className="ready-head">
            <span className="exam-round-pill">Ready check</span>
            <span className="exam-muted">
              {exam.repo_name} · {exam.functions_found_count} functions ·{" "}
              {exam.facts_extracted_count} AST facts
            </span>
          </div>

          <h1>Before entering the examination room</h1>

          {exam.warnings.length > 0 ? (
            <div className="exam-integrity-banner">
              {exam.warnings.map((w, i) => (
                <p key={i}>{w}</p>
              ))}
            </div>
          ) : null}

          <ul className="ready-checklist">
            <li>
              Full screen opens automatically when you enter. Leaving the tab or
              window pauses the exam and logs the timestamp under{" "}
              <strong>Context, not proof</strong>.
            </li>
            <li>Copy, cut, paste, and drag-and-drop are turned off during the exam.</li>
            <li>
              Audio answers are sent as one recording for transcription and deleted
              immediately after scoring.
            </li>
            <li>
              <strong>{exam.fair_scoring_notice}</strong>
            </li>
          </ul>

          <div className="ready-mic-box">
            <div>
              <strong>Microphone check</strong>
              <p className="exam-muted">{micStatus}</p>
            </div>
            <div className="ready-mic-meter" aria-hidden="true">
              <div
                className="ready-mic-fill"
                style={{ width: `${micLevel}%` }}
              />
            </div>
            <button
              type="button"
              className="exam-secondary-btn"
              onClick={handleMicTest}
            >
              Test microphone
            </button>
          </div>

          <label className="ready-consent-label">
            <input
              type="checkbox"
              checked={consentChecked}
              onChange={(e) => setConsentChecked(e.target.checked)}
            />
            <span>
              I understand the exam rules and consent to speech transcription during
              this viva.
            </span>
          </label>

          {errorMsg ? (
            <p className="exam-inline-err" role="alert">
              {errorMsg}
            </p>
          ) : null}

          <div className="ready-actions">
            <button
              type="button"
              className="exam-primary-btn"
              disabled={!consentChecked || entering}
              onClick={handleEnterExamRoom}
            >
              {entering ? "Entering room..." : "Enter exam room"}
            </button>
            <button
              type="button"
              className="exam-secondary-btn"
              onClick={() => setSplitView((v) => !v)}
            >
              {splitView ? "Hide Side-by-Side Judge" : "Side-by-Side Judge"}
            </button>
            <a
              href={`/judge?id=${encodeURIComponent(exam.exam_id)}`}
              target="_blank"
              rel="noopener noreferrer"
              className="exam-ghost-btn"
            >
              Open Judge Console ↗
            </a>
            <Link href="/" className="exam-ghost-btn">
              Cancel
            </Link>
          </div>
        </div>
        {splitView ? (
          <aside className="exam-split-judge-standalone" aria-label="Side-by-side Judge Console">
            <iframe
              title="Live Judge Console"
              src={`/judge?id=${encodeURIComponent(exam.exam_id)}`}
            />
          </aside>
        ) : null}
      </main>
    );
  }

  if (exam.state === "complete") {
    return (
      <main className="exam-stage-root">
        <header className="exam-topbar">
          <div>
            <strong>VivaVoce Exam</strong> · {exam.repo_name}
          </div>
          <div className="exam-topbar-metrics">
            <span>Status: Completed</span>
          </div>
        </header>
        <div className="exam-center-card" style={{ margin: "40px auto" }}>
          <span className="exam-round-pill">Exam complete</span>
          <h1>Waiting for judge review</h1>
          <p className="exam-muted">
            Both rounds have concluded and all answers are saved. Once the judge
            finalizes the report, you can view or print your PDF report here.
          </p>
          {errorMsg ? (
            <p className="exam-inline-warn" role="status">
              {errorMsg}
            </p>
          ) : null}
          <div className="exam-btn-row">
            <button
              type="button"
              className="exam-primary-btn"
              onClick={async () => {
                setErrorMsg(null);
                try {
                  const rep = await getStudentFinalReport(exam.exam_id);
                  setReport(rep);
                } catch (err) {
                  setErrorMsg(
                    err instanceof Error
                      ? err.message
                      : "Waiting for the judge to finalize.",
                  );
                }
              }}
            >
              Check final report
            </button>
            <Link href={`/judge?id=${encodeURIComponent(exam.exam_id)}`} className="exam-secondary-btn">
              Open Judge Console
            </Link>
          </div>
        </div>
      </main>
    );
  }

  return (
    <main className="exam-stage-root">
      <header className="exam-topbar">
        <div className="exam-topbar-brand">
          <strong>VivaVoce Exam</strong>
          <span className="exam-topbar-sep">·</span>
          <span>{exam.repo_name}</span>
          <span className="exam-topbar-sep">·</span>
          <span>{exam.student}</span>
        </div>

        <div className="exam-topbar-metrics">
          <span className="exam-clock-pill">
            {exam.state === "round2" ? "Round 2" : "Round 1"} ·{" "}
            {formatClock(exam.round_remaining_seconds)}
          </span>
          <span className="exam-clock-pill">
            Total · {formatClock(exam.total_remaining_seconds)}
          </span>
          <span className="exam-leaves-pill">Leaves: {exam.leave_count}</span>
          <button
            type="button"
            className="exam-topbar-btn"
            onClick={() => setSplitView((v) => !v)}
          >
            {splitView ? "Single View" : "Side-by-Side Judge"}
          </button>
          <a
            href={`/judge?id=${encodeURIComponent(exam.exam_id)}`}
            target="_blank"
            rel="noopener noreferrer"
            className="exam-topbar-btn"
          >
            Judge Console ↗
          </a>
        </div>
      </header>

      <div className={splitView ? "exam-split-layout" : undefined}>
        <div className={splitView ? "exam-split-left" : undefined}>
          <IntegrityGuard
            exam={exam}
            tabId={tabId}
            liveCaption={liveCaption}
            splitActive={splitView}
            micPromptActiveRef={micPromptActiveRef}
            onExamUpdate={setExam}
            onTabConflict={setTabConflict}
          >
            <div className="exam-stage-body">
              {exam.state === "round2" ? (
                <Round2TeacherStage
                  exam={exam}
                  tabId={tabId}
                  micPromptActiveRef={micPromptActiveRef}
                  onLiveCaption={setLiveCaption}
                  onExamUpdate={setExam}
                />
              ) : (
                <Round1Stage
                  exam={exam}
                  tabId={tabId}
                  micPromptActiveRef={micPromptActiveRef}
                  onExamUpdate={setExam}
                />
              )}
            </div>
          </IntegrityGuard>
        </div>
        {splitView ? (
          <aside className="exam-split-judge" aria-label="Side-by-side Judge Console">
            <iframe
              title="Live Judge Console"
              src={`/judge?id=${encodeURIComponent(exam.exam_id)}`}
            />
          </aside>
        ) : null}
      </div>
    </main>
  );
}
