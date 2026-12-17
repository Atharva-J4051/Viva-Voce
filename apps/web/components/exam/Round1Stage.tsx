"use client";

import { useState } from "react";
import { enterRound2, requestHint } from "../../lib/examApi";
import type { StudentExamView } from "../../lib/examTypes";
import { AudioAnswerCapture } from "./AudioAnswerCapture";
import { ExamCodePanel } from "./ExamCodePanel";

interface Round1StageProps {
  exam: StudentExamView;
  tabId: string;
  micPromptActiveRef: React.MutableRefObject<boolean>;
  onExamUpdate: (view: StudentExamView) => void;
}

export function Round1Stage({
  exam,
  tabId,
  micPromptActiveRef,
  onExamUpdate,
}: Round1StageProps) {
  const [ackBanner, setAckBanner] = useState<string | null>(null);
  const [gateError, setGateError] = useState<string | null>(null);
  const [enteringR2, setEnteringR2] = useState(false);

  const activeQ = exam.active_question;

  const handleHint = async () => {
    if (!activeQ) return;
    try {
      const hintRes = await requestHint(exam.exam_id, activeQ.question_id, tabId);
      if (exam.active_question) {
        onExamUpdate({
          ...exam,
          active_question: {
            ...exam.active_question,
            hints_used: hintRes.hints_used,
            hints_remaining: hintRes.hints_remaining,
            revealed_hints: [...exam.active_question.revealed_hints, hintRes.hint],
          },
        });
      }
    } catch {
      // Quiet if no more hints
    }
  };

  const handleEnterRound2 = async () => {
    setEnteringR2(true);
    setGateError(null);
    try {
      const next = await enterRound2(exam.exam_id, tabId);
      onExamUpdate(next);
    } catch (err) {
      setGateError(
        err instanceof Error
          ? err.message
          : "Round 2 is locked until Round 1 is passed or unlocked by the judge.",
      );
    } finally {
      setEnteringR2(false);
    }
  };

  const isGateScreen =
    exam.state === "waiting_judge" ||
    exam.state === "not_passed" ||
    (exam.state === "round1" && !activeQ && exam.round1_status !== null);

  if (isGateScreen) {
    const decision = exam.round1_status || "waiting";
    return (
      <div className="exam-center-card">
        <span className="exam-round-pill">Round 1 complete</span>
        <h1>
          {decision === "passed"
            ? "Passed — Ready for Round 2"
            : decision === "not_passed"
              ? "Not passed"
              : "Waiting for judge review"}
        </h1>
        <p className="exam-muted">
          {decision === "passed"
            ? "You may continue into Round 2 with the Virtual Teacher."
            : decision === "not_passed"
              ? "Your Round 1 answers have been recorded. The judge will review and either unlock Round 2 or finalize your session."
              : "One or more answers need a quick look by the judge before continuing."}
        </p>

        {gateError ? (
          <p className="exam-inline-err" role="alert">
            {gateError}
          </p>
        ) : null}

        {decision === "passed" ? (
          <button
            type="button"
            className="exam-primary-btn"
            disabled={enteringR2}
            onClick={handleEnterRound2}
          >
            {enteringR2 ? "Entering Round 2..." : "Continue to Round 2"}
          </button>
        ) : (
          <button
            type="button"
            className="exam-secondary-btn"
            disabled={enteringR2}
            onClick={handleEnterRound2}
          >
            Check if judge unlocked Round 2
          </button>
        )}
      </div>
    );
  }

  if (!activeQ) {
    return (
      <div className="exam-center-card">
        <p>Loading next Round 1 question...</p>
      </div>
    );
  }

  return (
    <div className="exam-stage-grid">
      <ExamCodePanel
        file={activeQ.file}
        functionName={activeQ.function_name}
        startLine={activeQ.start}
        endLine={activeQ.end}
        snippet={activeQ.snippet}
        highlightKey={activeQ.question_id}
      />

      <section className="exam-question-card" aria-label="Round 1 question">
        <div className="exam-q-meta">
          <span className="exam-round-pill">Round 1</span>
          <span className="exam-tier-pill">{activeQ.tier.replace("_", " ")}</span>
          {activeQ.is_followup ? (
            <span className="exam-followup-pill">Follow-up</span>
          ) : null}
        </div>

        <h2 className="exam-question-heading">{activeQ.text}</h2>

        {ackBanner ? (
          <p className="exam-ack-banner" role="status">
            {ackBanner}
          </p>
        ) : null}

        <AudioAnswerCapture
          exam={exam}
          questionId={activeQ.question_id}
          tabId={tabId}
          micPromptActiveRef={micPromptActiveRef}
          hintsUsed={activeQ.hints_used}
          revealedHints={activeQ.revealed_hints}
          onHintTrigger={handleHint}
          onSubmitted={(updated, ack) => {
            setAckBanner(ack);
            onExamUpdate(updated);
          }}
        />

        <p className="exam-fair-notice">{exam.fair_scoring_notice}</p>
      </section>
    </div>
  );
}
