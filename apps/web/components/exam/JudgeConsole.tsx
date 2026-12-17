"use client";

import { useCallback, useEffect, useState } from "react";
import {
  authenticateJudge,
  getJudgeExamView,
  getJudgeFinalReport,
  judgeFinalizeExam,
  judgeOverrideScore,
  judgeSendFollowup,
  judgeUnlockRound2,
  judgeUnpauseExam,
  listJudgeExams,
} from "../../lib/examApi";
import {
  normalizeClaim,
  normalizeScore,
  type ExamFinalReport as ExamFinalReportType,
  type JudgeAnswerRecord,
  type JudgeExamSummary,
  type JudgeExamView,
} from "../../lib/examTypes";
import { ExamFinalReport } from "./ExamFinalReport";

const TIERS = [
  "code_walkthrough",
  "design_rationale",
  "edge_case",
  "modification_challenge",
];

function formatClock(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}

export function JudgeConsole({ initialExamId }: { initialExamId?: string }) {
  const [pin, setPin] = useState("");
  const [authedPin, setAuthedPin] = useState<string | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);

  const [exams, setExams] = useState<JudgeExamSummary[]>([]);
  const [selectedId, setSelectedId] = useState<string>(initialExamId || "");
  const [view, setView] = useState<JudgeExamView | null>(null);
  const [report, setReport] = useState<ExamFinalReportType | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Selected code snippet for "Show me the line"
  const [focusedAnswer, setFocusedAnswer] = useState<JudgeAnswerRecord | null>(null);

  // Interactive judge actions
  const [overrideScore, setOverrideScore] = useState<Record<string, string>>({});
  const [overrideReason, setOverrideReason] = useState<Record<string, string>>({});
  const [unlockReason, setUnlockReason] = useState("");
  const [followupPrompt, setFollowupPrompt] = useState("");
  const [busyAction, setBusyAction] = useState(false);

  // Load saved PIN in sessionStorage
  useEffect(() => {
    if (typeof window === "undefined") return;
    const saved = window.sessionStorage.getItem("vivavoce_judge_pin");
    if (saved) setAuthedPin(saved);
  }, []);

  const refreshData = useCallback(async () => {
    if (!authedPin) return;
    try {
      const listRes = await listJudgeExams(authedPin);
      if (listRes.exams.length > 0) {
        setExams(listRes.exams);
      }
      const targetId = selectedId || listRes.exams[0]?.exam_id || "";
      if (targetId && targetId !== selectedId) {
        setSelectedId(targetId);
      }
      if (targetId) {
        try {
          const jv = await getJudgeExamView(targetId, authedPin);
          setView(jv);
          if (jv.state === "finalized") {
            const rep = await getJudgeFinalReport(targetId, authedPin);
            setReport(rep);
          } else {
            setReport(null);
          }
          setErrorMsg(null);
        } catch (innerErr) {
          // Transient worker miss on serverless hosts shouldn't clear active view
          if (!view) {
            setErrorMsg(
              innerErr instanceof Error
                ? innerErr.message
                : "Could not load selected exam.",
            );
          }
        }
      }
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : "Could not refresh judge view.",
      );
    }
  }, [authedPin, selectedId, view]);

  useEffect(() => {
    if (!authedPin) return;
    refreshData();
    const timer = window.setInterval(refreshData, 2000);
    return () => window.clearInterval(timer);
  }, [authedPin, refreshData]);

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault();
    setAuthError(null);
    try {
      await authenticateJudge(pin.trim());
      if (typeof window !== "undefined") {
        window.sessionStorage.setItem("vivavoce_judge_pin", pin.trim());
      }
      setAuthedPin(pin.trim());
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Incorrect PIN.");
    }
  };

  if (!authedPin) {
    return (
      <main className="judge-login-page">
        <form onSubmit={handleLogin} className="judge-login-card">
          <span className="exam-round-pill">Judge Console</span>
          <h1>Enter judge PIN</h1>
          <p className="exam-muted">
            Live grading guide, fact-checked claims, score override, and Round 2
            controls.
          </p>
          <label htmlFor="judge-pin" className="exam-typed-label">
            Judge PIN
          </label>
          <input
            id="judge-pin"
            type="password"
            className="judge-input"
            value={pin}
            onChange={(e) => setPin(e.target.value)}
            placeholder="Enter PIN (default 2026)"
            required
          />
          {authError ? (
            <p className="exam-inline-err" role="alert">
              {authError}
            </p>
          ) : null}
          <button type="submit" className="exam-primary-btn">
            Open Judge Console
          </button>
        </form>
      </main>
    );
  }

  if (report) {
    return (
      <main className="judge-shell">
        <div className="judge-topbar no-print">
          <button
            type="button"
            className="exam-ghost-light-btn"
            onClick={() => setReport(null)}
          >
            ← Back to live console
          </button>
          <button
            type="button"
            className="exam-ghost-light-btn"
            onClick={() => {
              if (typeof window !== "undefined") {
                window.sessionStorage.removeItem("vivavoce_judge_pin");
              }
              setAuthedPin(null);
            }}
          >
            Sign out
          </button>
        </div>
        <ExamFinalReport report={report} />
      </main>
    );
  }

  const activeAnswer: JudgeAnswerRecord | null =
    focusedAnswer || (view?.answers.length ? view.answers[view.answers.length - 1] : null);
  const codeToShow = activeAnswer
    ? {
        file: activeAnswer.file,
        start: activeAnswer.start,
        end: activeAnswer.end,
        snippet: activeAnswer.snippet,
        fn: activeAnswer.function_name,
      }
    : view?.active_question
      ? {
          file: view.active_question.file,
          start: view.active_question.start,
          end: view.active_question.end,
          snippet: view.active_question.snippet,
          fn: view.active_question.function_name,
        }
      : null;

  const uniqueModules = Array.from(
    new Set((view?.coverage_cells || []).map((c) => c.module)),
  );

  return (
    <main className="judge-shell">
      <header className="judge-topbar">
        <div className="judge-topbar-left">
          <span className="exam-round-pill">Judge Console</span>
          <select
            aria-label="Select exam session"
            className="judge-select"
            value={selectedId}
            onChange={(e) => {
              setSelectedId(e.target.value);
              setFocusedAnswer(null);
            }}
          >
            {exams.length === 0 ? (
              <option value="">No active exam sessions yet</option>
            ) : null}
            {exams.map((ex) => (
              <option key={ex.exam_id} value={ex.exam_id}>
                {ex.student} · {ex.repo_name} ({ex.state})
              </option>
            ))}
          </select>
        </div>

        {view ? (
          <div className="judge-topbar-right">
            <span>State: {view.state}</span>
            <span>Round: {formatClock(view.round_remaining_seconds)}</span>
            <span>Total: {formatClock(view.total_remaining_seconds)}</span>
            <button
              type="button"
              className="exam-primary-btn"
              disabled={busyAction}
              onClick={async () => {
                setBusyAction(true);
                try {
                  const rep = await judgeFinalizeExam(view.exam_id, authedPin);
                  setReport(rep);
                } catch (err) {
                  setErrorMsg(err instanceof Error ? err.message : "Finalize failed");
                } finally {
                  setBusyAction(false);
                }
              }}
            >
              Finalize &amp; Report
            </button>
          </div>
        ) : null}
      </header>

      {errorMsg ? (
        <div className="exam-toast-banner" role="alert">
          {errorMsg}
        </div>
      ) : null}

      {!view ? (
        <div className="judge-empty">
          <p>Waiting for a candidate exam to start. Refreshing every 2 seconds...</p>
        </div>
      ) : (
        <div className="judge-layout">
          {/* Left column: Plain-English Guide + Code Evidence + Term Helper */}
          <section className="judge-col">
            <div className="judge-card">
              <h2>Active Question &amp; Guide</h2>
              {view.active_question ? (
                <>
                  <p className="judge-q-text">{view.active_question.text}</p>
                  <div className="judge-plain-box">
                    <strong>What this code does</strong>
                    <p>{view.active_question.plain_english}</p>
                  </div>
                  <div className="judge-good-box">
                    <strong>What a good answer would include</strong>
                    <p>{view.active_question.good_answer}</p>
                    {view.active_question.key_points.length > 0 ? (
                      <ul className="judge-kp-list">
                        {view.active_question.key_points.map((kp) => (
                          <li key={kp.fact_id}>{kp.description}</li>
                        ))}
                      </ul>
                    ) : null}
                  </div>
                </>
              ) : (
                <p className="exam-muted">No active question currently open.</p>
              )}
            </div>

            {codeToShow ? (
              <div className="judge-card">
                <div className="judge-card-head">
                  <strong>
                    {codeToShow.file} ({codeToShow.fn}) · L{codeToShow.start}–
                    {codeToShow.end}
                  </strong>
                  {focusedAnswer ? (
                    <button
                      type="button"
                      className="exam-ghost-btn"
                      onClick={() => setFocusedAnswer(null)}
                    >
                      Show active line
                    </button>
                  ) : null}
                </div>
                <pre className="judge-code-pre">{codeToShow.snippet}</pre>
              </div>
            ) : null}

            {view.term_helpers.length > 0 ? (
              <div className="judge-card">
                <h2>Term helper</h2>
                <ul className="judge-term-list">
                  {view.term_helpers.map((t) => (
                    <li key={t.term}>
                      <code>{t.term}</code> — {t.meaning}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </section>

          {/* Right column: Fact-checked Claims, Score Parts, Override, Coverage Matrix & Integrity */}
          <section className="judge-col">
            {view.live_caption ? (
              <div className="judge-card judge-live-bar">
                <strong>Live captions:</strong> {view.live_caption}
              </div>
            ) : null}

            {view.paused ? (
              <div className="judge-alert-card">
                <strong>Candidate exam is paused</strong>
                <p>{view.pause_reason}</p>
                <button
                  type="button"
                  className="exam-primary-btn"
                  disabled={busyAction}
                  onClick={async () => {
                    setBusyAction(true);
                    try {
                      const next = await judgeUnpauseExam(view.exam_id, authedPin);
                      setView(next);
                    } finally {
                      setBusyAction(false);
                    }
                  }}
                >
                  Unpause exam
                </button>
              </div>
            ) : null}

            {view.state === "waiting_judge" || view.state === "not_passed" ? (
              <div className="judge-card">
                <h2>Round 1 Gate ({view.round1_decision || "waiting"})</h2>
                <p className="exam-muted">
                  Pass mark: {view.pass_mark.toFixed(1)}/10. You can manually unlock
                  Round 2 with a logged reason.
                </p>
                <div className="judge-inline-form">
                  <input
                    type="text"
                    className="judge-input"
                    placeholder="Reason for unlocking Round 2..."
                    value={unlockReason}
                    onChange={(e) => setUnlockReason(e.target.value)}
                  />
                  <button
                    type="button"
                    className="exam-primary-btn"
                    disabled={busyAction || !unlockReason.trim()}
                    onClick={async () => {
                      setBusyAction(true);
                      try {
                        const next = await judgeUnlockRound2(
                          view.exam_id,
                          authedPin,
                          unlockReason.trim(),
                        );
                        setView(next);
                        setUnlockReason("");
                      } finally {
                        setBusyAction(false);
                      }
                    }}
                  >
                    Unlock Round 2
                  </button>
                </div>
              </div>
            ) : null}

            <div className="judge-card">
              <h2>Evaluated Answers &amp; Fact Checks</h2>
              {view.answers.length === 0 ? (
                <p className="exam-muted">No submitted answers yet.</p>
              ) : (
                view.answers
                  .slice()
                  .reverse()
                  .map((ans) => {
                    const ns = ans.score ? normalizeScore(ans.score) : null;
                    return (
                    <article key={ans.answer_id} className="judge-answer-block">
                      <div className="judge-answer-head">
                        <div>
                          <span className="exam-round-pill">Round {ans.round}</span>{" "}
                          <span className="exam-symbol-pill">{ans.function_name}</span>
                          <span className="exam-mode-tag">{ans.mode}</span>
                        </div>
                        {ns ? (
                          <div className="judge-score-summary">
                            <span
                              className={`traffic-pill light-${ns.light}`}
                            >
                              {ns.light.toUpperCase()}
                            </span>
                            <strong>{ns.effectiveTotal.toFixed(1)} / 10</strong>
                          </div>
                        ) : (
                          <span className="exam-muted">Evaluating...</span>
                        )}
                      </div>

                      <p className="judge-ans-text">
                        {ans.final_text || ans.raw_text}
                      </p>

                      {ns ? (
                        <>
                          {ns.needsReview ? (
                            <p className="judge-review-flag">
                              Needs human review: {ns.reviewReason}
                            </p>
                          ) : null}

                          <div className="score-bars-grid">
                            <div className="score-bar-item">
                              <div className="score-bar-label">
                                <span>Correctness (Verified AST)</span>
                                <strong>{ns.correctness.toFixed(1)}/4</strong>
                              </div>
                              <div className="score-bar-track">
                                <div
                                  className="score-bar-fill bar-supported"
                                  style={{
                                    width: `${(ns.correctness / 4) * 100}%`,
                                  }}
                                />
                              </div>
                            </div>
                            <div className="score-bar-item">
                              <div className="score-bar-label">
                                <span>Completeness (AI judgement)</span>
                                <strong>{ns.completeness.toFixed(1)}/2</strong>
                              </div>
                              <div className="score-bar-track">
                                <div
                                  className="score-bar-fill bar-action"
                                  style={{
                                    width: `${(ns.completeness / 2) * 100}%`,
                                  }}
                                />
                              </div>
                            </div>
                            <div className="score-bar-item">
                              <div className="score-bar-label">
                                <span>Consistency</span>
                                <strong>{ns.consistency.toFixed(1)}/2</strong>
                              </div>
                              <div className="score-bar-track">
                                <div
                                  className="score-bar-fill bar-action"
                                  style={{
                                    width: `${(ns.consistency / 2) * 100}%`,
                                  }}
                                />
                              </div>
                            </div>
                            <div className="score-bar-item">
                              <div className="score-bar-label">
                                <span>Depth (AI judgement)</span>
                                <strong>{ns.depth.toFixed(1)}/2</strong>
                              </div>
                              <div className="score-bar-track">
                                <div
                                  className="score-bar-fill bar-action"
                                  style={{
                                    width: `${(ns.depth / 2) * 100}%`,
                                  }}
                                />
                              </div>
                            </div>
                          </div>
                        </>
                      ) : null}

                      {ans.claims.length > 0 ? (
                        <ul className="judge-claim-list">
                          {ans.claims.map((rawCl, i) => {
                            const cl = normalizeClaim(rawCl);
                            return (
                            <li key={i} className={`claim-row verdict-${cl.verdict}`}>
                              <span>
                                <strong>{cl.verdict}:</strong> {cl.text}{" "}
                                <em className="exam-muted">({cl.reason})</em>
                              </span>
                              <button
                                type="button"
                                className="exam-ghost-btn"
                                onClick={() => setFocusedAnswer(ans)}
                              >
                                Show me the line
                              </button>
                            </li>
                            );
                          })}
                        </ul>
                      ) : null}

                      {ans.suggested_followup ? (
                        <div className="judge-followup-suggest">
                          <span>
                            <strong>Suggested follow-up:</strong>{" "}
                            {ans.suggested_followup}
                          </span>
                          <button
                            type="button"
                            className="exam-secondary-btn"
                            disabled={busyAction}
                            onClick={async () => {
                              setBusyAction(true);
                              try {
                                const next = await judgeSendFollowup(
                                  view.exam_id,
                                  authedPin,
                                  {
                                    question_id: ans.question_id,
                                    prompt: ans.suggested_followup || "",
                                  },
                                );
                                setView(next);
                              } finally {
                                setBusyAction(false);
                              }
                            }}
                          >
                            Ask candidate
                          </button>
                        </div>
                      ) : null}

                      <div className="judge-override-box">
                        <input
                          type="number"
                          min={0}
                          max={10}
                          step={0.5}
                          className="judge-num-input"
                          placeholder={
                            ns ? String(ns.effectiveTotal) : "Score"
                          }
                          value={overrideScore[ans.answer_id] || ""}
                          onChange={(e) =>
                            setOverrideScore((prev) => ({
                              ...prev,
                              [ans.answer_id]: e.target.value,
                            }))
                          }
                        />
                        <input
                          type="text"
                          className="judge-input"
                          placeholder="Reason (required for override)..."
                          value={overrideReason[ans.answer_id] || ""}
                          onChange={(e) =>
                            setOverrideReason((prev) => ({
                              ...prev,
                              [ans.answer_id]: e.target.value,
                            }))
                          }
                        />
                        <button
                          type="button"
                          className="exam-secondary-btn"
                          disabled={
                            busyAction ||
                            !overrideScore[ans.answer_id] ||
                            !(overrideReason[ans.answer_id] || "").trim()
                          }
                          onClick={async () => {
                            setBusyAction(true);
                            try {
                              const next = await judgeOverrideScore(
                                view.exam_id,
                                authedPin,
                                {
                                  answer_id: ans.answer_id,
                                  judge_total: Number(overrideScore[ans.answer_id]),
                                  judge_reason: overrideReason[ans.answer_id].trim(),
                                },
                              );
                              setView(next);
                            } finally {
                              setBusyAction(false);
                            }
                          }}
                        >
                          Override
                        </button>
                      </div>
                    </article>
                    );
                  })
              )}
            </div>

            {view.active_question ? (
              <div className="judge-card">
                <h2>Custom Follow-up</h2>
                <div className="judge-inline-form">
                  <input
                    type="text"
                    className="judge-input"
                    placeholder="Ask a specific follow-up on the active hotspot..."
                    value={followupPrompt}
                    onChange={(e) => setFollowupPrompt(e.target.value)}
                  />
                  <button
                    type="button"
                    className="exam-secondary-btn"
                    disabled={busyAction || !followupPrompt.trim()}
                    onClick={async () => {
                      if (!view.active_question) return;
                      setBusyAction(true);
                      try {
                        const next = await judgeSendFollowup(view.exam_id, authedPin, {
                          question_id: view.active_question.question_id,
                          prompt: followupPrompt.trim(),
                        });
                        setFollowupPrompt("");
                        setView(next);
                      } finally {
                        setBusyAction(false);
                      }
                    }}
                  >
                    Queue follow-up
                  </button>
                </div>
              </div>
            ) : null}

            <div className="judge-card">
              <h2>Coverage Matrix ({uniqueModules.length} modules × 4 tiers)</h2>
              <table className="coverage-grid-table">
                <thead>
                  <tr>
                    <th>Module</th>
                    {TIERS.map((t) => (
                      <th key={t}>{t.replace("_", " ")}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {uniqueModules.map((mod) => (
                    <tr key={mod}>
                      <td className="coverage-mod-name">{mod}</td>
                      {TIERS.map((t) => {
                        const cell = view.coverage_cells.find(
                          (c) => c.module === mod && c.tier === t,
                        );
                        const status = cell?.status || "not_asked";
                        return (
                          <td key={t}>
                            <span className={`cov-dot cov-${status}`}>
                              {status === "not_asked"
                                ? "·"
                                : cell?.score !== null && cell?.score !== undefined
                                  ? cell.score.toFixed(1)
                                  : status[0].toUpperCase()}
                            </span>
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {view.consistency_notes.length > 0 ? (
              <div className="judge-card">
                <h2>Round consistency check</h2>
                <ul className="report-list">
                  {view.consistency_notes.map((n, i) => (
                    <li key={i}>
                      <strong>{n.module}:</strong> {n.note}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            <div className="judge-card">
              <h2>
                Context, not proof ({view.integrity.leave_count} screen leaves)
              </h2>
              {view.integrity.timeline.length === 0 ? (
                <p className="exam-muted">No screen leaves or paste attempts logged.</p>
              ) : (
                <ul className="report-list">
                  {view.integrity.timeline.map((ev) => (
                    <li key={ev.incident_id}>{ev.label}</li>
                  ))}
                </ul>
              )}
            </div>
          </section>
        </div>
      )}
    </main>
  );
}
