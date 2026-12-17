"use client";
import { useEffect, useState, type FormEvent } from "react";
import type { Question } from "@/lib/types";
import CodeViewer from "./CodeViewer";
import VoiceButton from "./VoiceButton";

export interface Exchange { question: string; answer: string; feedback: string; isFollowUp: boolean }

export const tierLabel = (tier: string) => {
  const words = tier.replace(/_/g, " ").toLowerCase();
  return words.charAt(0).toUpperCase() + words.slice(1);
};

interface Props {
  question: Question;
  number: number;
  total: number;
  isFollowUp: boolean;
  history: Exchange[];
  busy: boolean;
  onSubmit: (text: string) => Promise<boolean>;
}

export default function Viva({ question, number, total, isFollowUp, history, busy, onSubmit }: Props) {
  const [text, setText] = useState("");
  const [speaking, setSpeaking] = useState(false);

  useEffect(() => {
    setSpeaking(false);
    return () => {
      if (typeof window !== "undefined" && "speechSynthesis" in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, [question.question_id]);

  function toggleSpeak() {
    if (typeof window === "undefined" || !("speechSynthesis" in window)) return;
    if (speaking) {
      window.speechSynthesis.cancel();
      setSpeaking(false);
      return;
    }
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(question.question);
    u.rate = 0.98;
    u.onend = () => setSpeaking(false);
    u.onerror = () => setSpeaking(false);
    setSpeaking(true);
    window.speechSynthesis.speak(u);
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!text.trim() || busy) return;
    if (typeof window !== "undefined" && "speechSynthesis" in window) {
      window.speechSynthesis.cancel();
      setSpeaking(false);
    }
    if (await onSubmit(text.trim())) setText("");
  }

  const canSpeak = typeof window !== "undefined" && "speechSynthesis" in window;

  return (
    <div className="viva">
      <section className="asking">
        <div className="count">
          <span>Question {number} of {total}</span>
          <span className="dots" aria-hidden="true">
            {Array.from({ length: total }, (_, i) => (
              <i key={i} className={i + 1 < number ? "done" : i + 1 === number ? "now" : ""} />
            ))}
          </span>
        </div>
        <p className={isFollowUp ? "tier follow" : "tier"}>
          {isFollowUp ? "Follow-up on your last answer" : tierLabel(question.tier)}
        </p>
        <h1>{question.question}</h1>

        <form onSubmit={submit}>
          <label htmlFor="answer">Your answer</label>
          <textarea id="answer" rows={7} value={text} readOnly={busy}
            placeholder="Explain it as you would to your examiner."
            onChange={(e) => setText(e.target.value)} />
          <div className="actions">
            <div className="voice-tools">
              <VoiceButton disabled={busy} onText={(t) => setText((old) => (old ? `${old} ${t}` : t))} />
              {canSpeak && (
                <button type="button" className="secondary" onClick={toggleSpeak}>
                  {speaking ? "Stop audio" : "Hear question"}
                </button>
              )}
            </div>
            <button className="primary" type="submit" disabled={busy || !text.trim()}>
              {busy ? "Submitting…" : "Submit answer"}
            </button>
          </div>
        </form>

        {history.length > 0 && (
          <details className="history" open={isFollowUp}>
            <summary>Earlier answers ({history.length})</summary>
            {history.map((h, i) => (
              <article key={i}>
                <h2>{h.question}</h2>
                <p>{h.answer}</p>
                <p className="feedback">{h.feedback}</p>
              </article>
            ))}
          </details>
        )}
      </section>

      <section className="evidence" aria-label="Code for this question">
        {question.evidence.length === 0 && <p>No code was attached to this question.</p>}
        {question.evidence.map((e) => <CodeViewer key={e.evidence_id} evidence={e} />)}
      </section>
    </div>
  );
}
