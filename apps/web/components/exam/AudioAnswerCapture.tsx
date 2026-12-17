"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  applyCorrections,
  ExamApiError,
  reportIncident,
  submitAudioAnswer,
  submitTypedAnswer,
} from "../../lib/examApi";
import type { AudioAnswerPayload, StudentExamView } from "../../lib/examTypes";
import { usePasteBlockHandler } from "./IntegrityGuard";

interface SpeechRecLike {
  continuous: boolean;
  interimResults: boolean;
  lang: string;
  onresult: ((event: { results: ArrayLike<{ 0: { transcript: string } }> }) => void) | null;
  onerror: (() => void) | null;
  start(): void;
  stop(): void;
}

interface AudioAnswerCaptureProps {
  exam: StudentExamView;
  questionId: string;
  tabId: string;
  micPromptActiveRef: React.MutableRefObject<boolean>;
  maxSeconds?: number;
  allowTyped?: boolean;
  onStreamChange?: (stream: MediaStream | null) => void;
  onListeningChange?: (listening: boolean) => void;
  onLiveCaption?: (caption: string) => void;
  onSubmitted: (updated: StudentExamView, ackMessage: string) => void;
  onHintTrigger?: () => void;
  hintsUsed?: number;
  revealedHints?: string[];
  isRound2?: boolean;
}

export function AudioAnswerCapture({
  exam,
  questionId,
  tabId,
  micPromptActiveRef,
  maxSeconds = 90,
  allowTyped = true,
  onStreamChange,
  onListeningChange,
  onLiveCaption,
  onSubmitted,
  onHintTrigger,
  hintsUsed = 0,
  revealedHints = [],
  isRound2 = false,
}: AudioAnswerCaptureProps) {
  const [mode, setMode] = useState<"voice" | "typed">("voice");
  const [recording, setRecording] = useState(false);
  const [secondsLeft, setSecondsLeft] = useState(maxSeconds);
  const [liveTranscript, setLiveTranscript] = useState("");
  const [typedText, setTypedText] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // Repo-aware symbol correction window (15s)
  const [pendingAudio, setPendingAudio] = useState<AudioAnswerPayload | null>(null);
  const [selectedIds, setSelectedIds] = useState<Record<string, boolean>>({});
  const [correctionSeconds, setCorrectionSeconds] = useState(15);

  const recorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<BlobPart[]>([]);
  const streamRef = useRef<MediaStream | null>(null);
  const speechRef = useRef<SpeechRecLike | null>(null);
  const prevLenRef = useRef<number>(0);

  const handleIntegrityTrigger = useCallback(
    (kind: "paste" | "bulk_input", detail?: string) => {
      reportIncident(exam.exam_id, {
        type: kind,
        detail: detail || kind,
        tab_id: tabId,
      }).catch(() => {});
    },
    [exam.exam_id, tabId],
  );

  const { pasteNotice, blockPasteProps } = usePasteBlockHandler(handleIntegrityTrigger);

  // Reset state on new question
  useEffect(() => {
    setRecording(false);
    setSecondsLeft(maxSeconds);
    setLiveTranscript("");
    setTypedText("");
    prevLenRef.current = 0;
    setErrorMsg(null);
    setPendingAudio(null);
    setSelectedIds({});
    setCorrectionSeconds(15);
  }, [questionId, maxSeconds]);

  const stopMediaTracks = useCallback(() => {
    if (speechRef.current) {
      try {
        speechRef.current.stop();
      } catch {
        // Ignore already stopped
      }
      speechRef.current = null;
    }
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((t) => t.stop());
      streamRef.current = null;
    }
    onStreamChange?.(null);
    onListeningChange?.(false);
  }, [onListeningChange, onStreamChange]);

  const finishRecordingAndUpload = useCallback(async () => {
    const rec = recorderRef.current;
    if (!rec || rec.state === "inactive") return;

    rec.onstop = async () => {
      stopMediaTracks();
      setRecording(false);
      const blob = new Blob(chunksRef.current, { type: "audio/webm" });
      chunksRef.current = [];
      if (blob.size < 64) {
        setErrorMsg("No audio captured. You can speak again or type your answer.");
        return;
      }

      setSubmitting(true);
      setErrorMsg(null);
      try {
        const res = await submitAudioAnswer(exam.exam_id, {
          question_id: questionId,
          audioBlob: blob,
          tab_id: tabId,
        });
        const audioPayload = res.audio_answer;
        if (audioPayload && audioPayload.corrections.length > 0) {
          const initial: Record<string, boolean> = {};
          audioPayload.corrections.forEach((c) => {
            initial[c.suggestion_id] = true;
          });
          setSelectedIds(initial);
          setPendingAudio(audioPayload);
          setCorrectionSeconds(15);
        } else {
          onSubmitted(res, audioPayload?.acknowledgement || "Thank you. Answer recorded.");
        }
      } catch (err) {
        if (err instanceof ExamApiError && err.status === 503) {
          setErrorMsg(
            "Voice transcription service is unavailable on this server. Please type your answer below.",
          );
          setMode("typed");
        } else {
          setErrorMsg(
            err instanceof Error
              ? err.message
              : "Could not transcribe audio. Please type your answer below.",
          );
        }
      } finally {
        setSubmitting(false);
      }
    };

    try {
      rec.stop();
    } catch {
      stopMediaTracks();
      setRecording(false);
    }
  }, [exam.exam_id, onSubmitted, questionId, stopMediaTracks, tabId]);

  // Recording countdown timer (90s max)
  useEffect(() => {
    if (!recording) return;
    if (secondsLeft <= 0) {
      finishRecordingAndUpload();
      return;
    }
    const t = window.setTimeout(() => setSecondsLeft((s) => s - 1), 1000);
    return () => window.clearTimeout(t);
  }, [finishRecordingAndUpload, recording, secondsLeft]);

  const confirmCorrections = useCallback(async () => {
    if (!pendingAudio) return;
    setSubmitting(true);
    try {
      const accepted = Object.entries(selectedIds)
        .filter(([, on]) => on)
        .map(([id]) => id);
      const res = await applyCorrections(exam.exam_id, pendingAudio.answer_id, {
        accepted_suggestion_ids: accepted,
        tab_id: tabId,
      });
      setPendingAudio(null);
      onSubmitted(res, res.last_answer?.acknowledgement || "Thank you. Answer recorded.");
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : "Could not confirm speech corrections.",
      );
    } finally {
      setSubmitting(false);
    }
  }, [exam.exam_id, onSubmitted, pendingAudio, selectedIds, tabId]);

  // 15-second auto-confirm countdown for symbol corrections
  useEffect(() => {
    if (!pendingAudio) return;
    if (correctionSeconds <= 0) {
      confirmCorrections();
      return;
    }
    const t = window.setTimeout(() => setCorrectionSeconds((s) => s - 1), 1000);
    return () => window.clearTimeout(t);
  }, [confirmCorrections, correctionSeconds, pendingAudio]);

  const startRecording = async () => {
    setErrorMsg(null);
    if (typeof navigator === "undefined" || !navigator.mediaDevices?.getUserMedia) {
      setErrorMsg("Microphone recording is unavailable in this browser. Please type your answer.");
      setMode("typed");
      return;
    }

    micPromptActiveRef.current = true;
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      micPromptActiveRef.current = false;
      streamRef.current = stream;
      onStreamChange?.(stream);
      onListeningChange?.(true);

      chunksRef.current = [];
      const rec = new MediaRecorder(stream);
      recorderRef.current = rec;
      rec.ondataavailable = (ev) => {
        if (ev.data && ev.data.size > 0) chunksRef.current.push(ev.data);
      };
      rec.start();
      setSecondsLeft(maxSeconds);
      setRecording(true);

      // Web Speech live captions preview (never scored directly)
      const SpeechCtor =
        (window as unknown as { SpeechRecognition?: new () => SpeechRecLike })
          .SpeechRecognition ||
        (window as unknown as { webkitSpeechRecognition?: new () => SpeechRecLike })
          .webkitSpeechRecognition;
      if (SpeechCtor) {
        try {
          const sr = new SpeechCtor();
          sr.continuous = true;
          sr.interimResults = true;
          sr.lang = "en-US";
          sr.onresult = (ev) => {
            const parts: string[] = [];
            for (let i = 0; i < ev.results.length; i += 1) {
              parts.push(ev.results[i][0]?.transcript || "");
            }
            const combined = parts.join(" ").trim();
            setLiveTranscript(combined);
            onLiveCaption?.(combined);
          };
          sr.onerror = () => {};
          sr.start();
          speechRef.current = sr;
        } catch {
          // Optional preview only
        }
      }
    } catch {
      micPromptActiveRef.current = false;
      setErrorMsg("Microphone permission was declined. You can type your answer instead.");
      setMode("typed");
    }
  };

  const handleTypedSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = typedText.trim();
    if (!cleaned || submitting) return;
    setSubmitting(true);
    setErrorMsg(null);
    try {
      const updated = await submitTypedAnswer(exam.exam_id, {
        question_id: questionId,
        answer_text: cleaned,
        mode: "typed",
        tab_id: tabId,
      });
      onSubmitted(
        updated,
        updated.last_answer?.acknowledgement || "Thank you. Answer recorded.",
      );
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : "Could not submit your answer.",
      );
    } finally {
      setSubmitting(false);
    }
  };

  // --- Symbol correction review UI (Section 6.3, 15s window, no retyping) ---
  if (pendingAudio) {
    return (
      <div className="exam-correction-box" role="region" aria-label="Speech term check">
        <div className="exam-correction-head">
          <strong>Check code names from your speech</strong>
          <span className="exam-timer-pill">{correctionSeconds}s</span>
        </div>
        <p className="exam-transcript-preview">&ldquo;{pendingAudio.raw_text}&rdquo;</p>
        <div className="exam-correction-list">
          {pendingAudio.corrections.map((c) => {
            const on = Boolean(selectedIds[c.suggestion_id]);
            return (
              <button
                key={c.suggestion_id}
                type="button"
                className={`exam-correction-chip${on ? " is-accepted" : ""}`}
                onClick={() =>
                  setSelectedIds((prev) => ({
                    ...prev,
                    [c.suggestion_id]: !prev[c.suggestion_id],
                  }))
                }
              >
                <span>&ldquo;{c.spoken_phrase}&rdquo;</span>
                <span>→</span>
                <code>{c.suggested_symbol}</code>
                <span>{on ? "✓" : "Keep as spoken"}</span>
              </button>
            );
          })}
        </div>
        <button
          type="button"
          className="exam-primary-btn"
          disabled={submitting}
          onClick={confirmCorrections}
        >
          {submitting ? "Saving..." : "Confirm & continue"}
        </button>
      </div>
    );
  }

  return (
    <div className="exam-answer-capture">
      {revealedHints.length > 0 ? (
        <div className="exam-hints-box" aria-live="polite">
          {revealedHints.map((h, i) => (
            <p key={i} className="exam-hint-item">
              <strong>Hint {i + 1}:</strong> {h}
            </p>
          ))}
        </div>
      ) : null}

      {pasteNotice ? (
        <p className="exam-inline-warn" role="alert">
          {pasteNotice}
        </p>
      ) : null}
      {errorMsg ? (
        <p className="exam-inline-err" role="alert">
          {errorMsg}
        </p>
      ) : null}

      {mode === "voice" ? (
        <div className="exam-voice-controls">
          <div className="exam-btn-row">
            {!recording ? (
              <button
                type="button"
                className="exam-primary-btn"
                disabled={submitting}
                onClick={startRecording}
              >
                {submitting ? "Processing answer..." : "Speak answer"}
              </button>
            ) : (
              <button
                type="button"
                className="exam-done-btn"
                onClick={finishRecordingAndUpload}
              >
                I&apos;m done ({secondsLeft}s)
              </button>
            )}

            {onHintTrigger && hintsUsed < 2 ? (
              <button
                type="button"
                className="exam-secondary-btn"
                disabled={submitting}
                onClick={onHintTrigger}
              >
                {isRound2 ? "I'm stuck" : `Hint (${2 - hintsUsed} left)`}
              </button>
            ) : null}

            {allowTyped && !recording ? (
              <button
                type="button"
                className="exam-ghost-btn"
                onClick={() => setMode("typed")}
              >
                Type instead (labelled typed)
              </button>
            ) : null}
          </div>

          {liveTranscript ? (
            <p className="exam-live-caption" aria-live="polite">
              {liveTranscript}
            </p>
          ) : null}
        </div>
      ) : (
        <form onSubmit={handleTypedSubmit} className="exam-typed-form">
          <div className="exam-typed-head">
            <label htmlFor={`answer-${questionId}`} className="exam-typed-label">
              Your answer <span className="exam-mode-tag">typed fallback</span>
            </label>
            <button
              type="button"
              className="exam-ghost-btn"
              onClick={() => setMode("voice")}
            >
              Use microphone
            </button>
          </div>
          <textarea
            id={`answer-${questionId}`}
            rows={4}
            className="exam-textarea"
            value={typedText}
            disabled={submitting}
            placeholder="Explain step by step using exact function names and conditions..."
            onChange={(e) => {
              const nextVal = e.target.value;
              const delta = nextVal.length - prevLenRef.current;
              prevLenRef.current = nextVal.length;
              if (delta > 40) {
                handleIntegrityTrigger("bulk_input", `typed_delta_${delta}`);
              }
              setTypedText(nextVal);
            }}
            {...blockPasteProps}
          />
          <div className="exam-btn-row">
            <button
              type="submit"
              className="exam-primary-btn"
              disabled={submitting || !typedText.trim()}
            >
              {submitting ? "Saving..." : "Submit answer"}
            </button>
            {onHintTrigger && hintsUsed < 2 ? (
              <button
                type="button"
                className="exam-secondary-btn"
                disabled={submitting}
                onClick={onHintTrigger}
              >
                {isRound2 ? "I'm stuck" : `Hint (${2 - hintsUsed} left)`}
              </button>
            ) : null}
          </div>
        </form>
      )}
    </div>
  );
}
