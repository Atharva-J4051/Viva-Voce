"use client";

import { useCallback, useEffect, useState } from "react";
import { requestHint } from "../../lib/examApi";
import type { StudentExamView } from "../../lib/examTypes";
import { AudioAnswerCapture } from "./AudioAnswerCapture";
import { ExamCodePanel } from "./ExamCodePanel";
import { VoiceRing } from "./VoiceRing";
import type { TeacherPhase } from "./VoiceRing";

interface Round2TeacherStageProps {
  exam: StudentExamView;
  tabId: string;
  micPromptActiveRef: React.MutableRefObject<boolean>;
  onLiveCaption?: (caption: string) => void;
  onExamUpdate: (view: StudentExamView) => void;
}

const NEUTRAL_ACKS = [
  "Thank you. Moving to the next question.",
  "Thank you. That is recorded.",
];

export function Round2TeacherStage({
  exam,
  tabId,
  micPromptActiveRef,
  onLiveCaption,
  onExamUpdate,
}: Round2TeacherStageProps) {
  const activeQ = exam.active_question;
  const [phase, setPhase] = useState<TeacherPhase>("asking");
  const [micStream, setMicStream] = useState<MediaStream | null>(null);
  const [ackText, setAckText] = useState<string | null>(null);
  const [silenceHintOffer, setSilenceHintOffer] = useState(false);

  const speakQuestionSentences = useCallback((text: string) => {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    setPhase("asking");
    const sentences = text
      .split(/(?<=[.?!])\s+/)
      .map((s) => s.trim())
      .filter(Boolean);
    if (!sentences.length) return;
    sentences.forEach((sentence, idx) => {
      const u = new SpeechSynthesisUtterance(sentence);
      u.rate = 0.98;
      if (idx === sentences.length - 1) {
        u.onend = () => setPhase("listening");
      }
      window.speechSynthesis.speak(u);
    });
  }, []);

  // Reset UI per question
  useEffect(() => {
    setPhase("asking");
    setSilenceHintOffer(false);
    const id = window.setTimeout(() => setPhase("listening"), 1200);
    return () => window.clearTimeout(id);
  }, [activeQ?.question_id]);

  // 20-second gentle silence prompt offering a small hint
  useEffect(() => {
    if (!activeQ || phase === "acknowledging") return;
    if (activeQ.hints_used >= 2) return;
    const t = window.setTimeout(() => setSilenceHintOffer(true), 20_000);
    return () => window.clearTimeout(t);
  }, [activeQ, phase]);

  const handleStuckHint = async () => {
    if (!activeQ) return;
    setSilenceHintOffer(false);
    try {
      const res = await requestHint(exam.exam_id, activeQ.question_id, tabId);
      if (exam.active_question) {
        onExamUpdate({
          ...exam,
          active_question: {
            ...exam.active_question,
            hints_used: res.hints_used,
            hints_remaining: res.hints_remaining,
            revealed_hints: [...exam.active_question.revealed_hints, res.hint],
          },
        });
      }
    } catch {
      // Ignore if limit reached
    }
  };

  if (!activeQ) {
    return (
      <div className="exam-center-card">
        <span className="exam-round-pill">Round 2 complete</span>
        <h1>Thank you for explaining your code</h1>
        <p className="exam-muted">
          The judge will finalize your report shortly. Your answers are preserved.
        </p>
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

      <section className="exam-teacher-stage" aria-label="Virtual Teacher stage">
        <div className="exam-teacher-top">
          <div className="exam-q-meta">
            <span className="exam-round-pill">Round 2 · Virtual Teacher</span>
            <span className="exam-tier-pill">{activeQ.tier.replace("_", " ")}</span>
            {activeQ.is_followup ? (
              <span className="exam-followup-pill">Follow-up</span>
            ) : null}
          </div>
          <button
            type="button"
            className="exam-ghost-light-btn"
            onClick={() => speakQuestionSentences(activeQ.text)}
          >
            Repeat question
          </button>
        </div>

        <VoiceRing phase={phase} stream={micStream} />

        <h2 className="exam-teacher-question">{activeQ.text}</h2>

        {ackText ? (
          <p className="exam-teacher-ack" role="status">
            {ackText}
          </p>
        ) : null}

        {silenceHintOffer ? (
          <div className="exam-silence-offer">
            <span>Would you like a small hint?</span>
            <button
              type="button"
              className="exam-secondary-btn"
              onClick={handleStuckHint}
            >
              Yes, show hint
            </button>
          </div>
        ) : null}

        <AudioAnswerCapture
          exam={exam}
          questionId={activeQ.question_id}
          tabId={tabId}
          micPromptActiveRef={micPromptActiveRef}
          isRound2
          hintsUsed={activeQ.hints_used}
          revealedHints={activeQ.revealed_hints}
          onHintTrigger={handleStuckHint}
          onStreamChange={setMicStream}
          onListeningChange={(listening) => {
            setPhase(listening ? "listening" : "thinking");
          }}
          onLiveCaption={onLiveCaption}
          onSubmitted={(updated) => {
            setPhase("acknowledging");
            const ack = NEUTRAL_ACKS[0];
            setAckText(ack);
            window.setTimeout(() => {
              setAckText(null);
              onExamUpdate(updated);
            }, 600);
          }}
        />

        <p className="exam-fair-notice-light">{exam.fair_scoring_notice}</p>
      </section>
    </div>
  );
}
