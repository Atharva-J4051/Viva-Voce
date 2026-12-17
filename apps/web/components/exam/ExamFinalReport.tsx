"use client";

import {
  normalizeClaim,
  normalizeScore,
  type ExamFinalReport as ExamFinalReportType,
} from "../../lib/examTypes";

interface ExamFinalReportProps {
  report: ExamFinalReportType;
}

const VERDICT_BADGE: Record<string, string> = {
  supported: "badge-supported",
  contradicted: "badge-contradicted",
  unverifiable: "badge-unverifiable",
};

const LIGHT_BADGE: Record<string, string> = {
  green: "light-green",
  amber: "light-amber",
  red: "light-red",
  grey: "light-grey",
};

export function ExamFinalReport({ report }: ExamFinalReportProps) {
  return (
    <div className="exam-report-page">
      <div className="exam-report-actions no-print">
        <div>
          <span className="exam-round-pill">Final Report</span>
          <h1>{report.repo_name}</h1>
          <p className="exam-muted">
            Candidate: <strong>{report.student}</strong> · Coverage:{" "}
            <strong>{report.coverage_summary}</strong>
          </p>
        </div>
        <button
          type="button"
          className="exam-primary-btn"
          onClick={() => window.print()}
        >
          Print / Save as PDF
        </button>
      </div>

      <section className="exam-report-card">
        <div className="exam-report-meta-grid">
          <div>
            <span className="meta-label">Repository</span>
            <p className="meta-val">{report.repo_url}</p>
          </div>
          <div>
            <span className="meta-label">Coverage</span>
            <p className="meta-val">{report.coverage_summary}</p>
          </div>
          <div>
            <span className="meta-label">Round 1 Gate</span>
            <p className="meta-val">
              {report.round1_decision || "pending"}
              {report.judge_unlock_reason
                ? ` (Unlocked by judge: ${report.judge_unlock_reason})`
                : ""}
            </p>
          </div>
          <div>
            <span className="meta-label">Verification mode</span>
            <p className="meta-val">
              {report.is_python_repo
                ? "Python AST Verified + AI Judgement"
                : "Needs human review (non-Python repository)"}
            </p>
          </div>
        </div>
      </section>

      <section className="exam-report-card">
        <h2>Questions, claims &amp; scores</h2>
        {report.questions.length === 0 ? (
          <p className="exam-muted">No questions answered in this session.</p>
        ) : (
          <div className="exam-report-questions">
            {report.questions.map((item, idx) => {
              const ns = item.score ? normalizeScore(item.score) : null;
              return (
              <article key={item.answer_id} className="report-q-block">
                <div className="report-q-head">
                  <div>
                    <span className="exam-round-pill">Round {item.round}</span>{" "}
                    <span className="exam-symbol-pill">{item.function_name}</span>
                    <h3>
                      Q{idx + 1}. {item.question_text}
                    </h3>
                  </div>
                  {ns ? (
                    <div className="report-score-badge-wrap">
                      <span
                        className={`traffic-pill ${LIGHT_BADGE[ns.light] || "light-grey"}`}
                      >
                        {ns.light.toUpperCase()}
                      </span>
                      <span className="score-total-num">
                        {ns.effectiveTotal.toFixed(1)} / 10
                      </span>
                    </div>
                  ) : null}
                </div>

                <div className="report-transcript">
                  <p>
                    <strong>Answer ({item.mode}):</strong> {item.final_text || item.raw_text}
                  </p>
                  {item.raw_text !== item.final_text && item.raw_text ? (
                    <p className="exam-muted">
                      <strong>Raw STT:</strong> {item.raw_text}
                    </p>
                  ) : null}
                  {item.hints_used > 0 ? (
                    <p className="exam-muted">
                      Hints used: {item.hints_used} (-{(item.hints_used * 0.5).toFixed(1)})
                    </p>
                  ) : null}
                </div>

                {item.claims.length > 0 ? (
                  <table className="claim-table">
                    <thead>
                      <tr>
                        <th>Claim</th>
                        <th>Fact status</th>
                        <th>Basis</th>
                      </tr>
                    </thead>
                    <tbody>
                      {item.claims.map((rawCl, cIdx) => {
                        const cl = normalizeClaim(rawCl);
                        return (
                        <tr key={cIdx}>
                          <td>{cl.text}</td>
                          <td>
                            <span
                              className={`verdict-pill ${VERDICT_BADGE[cl.verdict] || ""}`}
                            >
                              {cl.verdict}
                            </span>
                          </td>
                          <td>{cl.reason}</td>
                        </tr>
                        );
                      })}
                    </tbody>
                  </table>
                ) : null}

                {ns ? (
                  <div className="score-parts-row">
                    <span>
                      Correctness (Verified AST):{" "}
                      <strong>{ns.correctness.toFixed(1)}/4</strong>
                    </span>
                    <span>
                      Completeness (AI):{" "}
                      <strong>{ns.completeness.toFixed(1)}/2</strong>
                    </span>
                    <span>
                      Consistency:{" "}
                      <strong>{ns.consistency.toFixed(1)}/2</strong>
                    </span>
                    <span>
                      Depth (AI): <strong>{ns.depth.toFixed(1)}/2</strong>
                    </span>
                    {ns.judgeTotal !== null ? (
                      <span className="judge-override-note">
                        AI: {(ns.aiTotal ?? 0).toFixed(1)} → Judge Override:{" "}
                        <strong>{ns.judgeTotal.toFixed(1)}</strong> (
                        {ns.judgeReason})
                      </span>
                    ) : null}
                  </div>
                ) : null}
              </article>
              );
            })}
          </div>
        )}
      </section>

      {report.consistency_notes.length > 0 ? (
        <section className="exam-report-card">
          <h2>Round consistency check</h2>
          <p className="exam-muted">
            Flags where Round 1 vs Round 2 explanations differed (no automatic score
            deduction).
          </p>
          <ul className="report-list">
            {report.consistency_notes.map((n, i) => (
              <li key={i}>
                <strong>{n.module}:</strong> {n.note}
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <section className="exam-report-card">
        <h2>{report.integrity_heading}</h2>
        <p className="exam-muted">
          Recorded browser events during the session. Context only — not standalone
          evidence of authorship.
        </p>
        {report.integrity_timeline.length === 0 ? (
          <p>No integrity events recorded.</p>
        ) : (
          <ul className="report-list">
            {report.integrity_timeline.map((ev) => (
              <li key={ev.incident_id}>{ev.label}</li>
            ))}
          </ul>
        )}
      </section>

      <footer className="exam-report-footer">
        <p>{report.fair_scoring_notice}</p>
        <p>
          <strong>{report.disclaimer}</strong>
        </p>
      </footer>
    </div>
  );
}
