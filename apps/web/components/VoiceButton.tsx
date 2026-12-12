"use client";
import { useEffect, useRef, useState } from "react";

// Minimal types for the browser speech API, which TypeScript does not ship.
interface Recognition {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((e: { resultIndex: number; results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start(): void;
  stop(): void;
  abort(): void;
}
type RecognitionCtor = new () => Recognition;

export default function VoiceButton({ onText, disabled }: { onText: (t: string) => void; disabled: boolean }) {
  const [Ctor, setCtor] = useState<RecognitionCtor | null>(null);
  const [listening, setListening] = useState(false);
  const [problem, setProblem] = useState("");
  const active = useRef<Recognition | null>(null);

  useEffect(() => {
    const w = window as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor };
    const found = w.SpeechRecognition ?? w.webkitSpeechRecognition;
    if (found) setCtor(() => found);
    return () => {
      if (active.current) {
        active.current.onresult = null;
        active.current.abort();
      }
    };
  }, []);

  useEffect(() => {
    if (disabled) active.current?.stop();
  }, [disabled]);

  if (!Ctor) return <span className="muted">Voice input is not available in this browser. Type your answer.</span>;

  function toggle() {
    if (listening) return active.current?.stop();
    const rec = new Ctor!();
    rec.lang = "en-IN";
    rec.continuous = true;
    rec.interimResults = false;
    rec.onresult = (e) => {
      for (let i = e.resultIndex; i < e.results.length; i++) onText(e.results[i][0].transcript.trim());
    };
    rec.onerror = (e) =>
      setProblem(
        e.error === "not-allowed" || e.error === "service-not-allowed"
          ? "Microphone access was denied. You can type your answer, or allow the microphone in browser settings."
          : "Voice input stopped. You can type your answer.",
      );
    rec.onend = () => setListening(false);
    setProblem("");
    try {
      rec.start();
      active.current = rec;
      setListening(true);
    } catch {
      setProblem("Voice input could not start. You can type your answer.");
    }
  }

  return (
    <span className="voice">
      <button type="button" className="secondary" onClick={toggle} disabled={disabled} aria-pressed={listening}>
        {listening ? "Stop dictating" : "Dictate answer"}
      </button>
      {problem && <span role="alert">{problem}</span>}
    </span>
  );
}
