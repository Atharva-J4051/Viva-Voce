"use client";

import { useEffect, useRef, useState } from "react";

export type TeacherPhase = "asking" | "listening" | "thinking" | "acknowledging";

interface VoiceRingProps {
  phase: TeacherPhase;
  stream?: MediaStream | null;
}

export function VoiceRing({ phase, stream }: VoiceRingProps) {
  const [level, setLevel] = useState(0);
  const rafRef = useRef<number | null>(null);

  useEffect(() => {
    if (phase !== "listening" || !stream) {
      setLevel(0);
      return;
    }

    const AudioCtx =
      typeof window !== "undefined"
        ? window.AudioContext ||
          (window as unknown as { webkitAudioContext?: typeof AudioContext })
            .webkitAudioContext
        : undefined;
    if (!AudioCtx) return;

    let ctx: AudioContext | null = null;
    try {
      ctx = new AudioCtx();
      const source = ctx.createMediaStreamSource(stream);
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 256;
      source.connect(analyser);
      const data = new Uint8Array(analyser.frequencyBinCount);

      const tick = () => {
        analyser.getByteFrequencyData(data);
        let sum = 0;
        for (let i = 0; i < data.length; i += 1) {
          sum += data[i];
        }
        const avg = data.length ? sum / data.length / 255 : 0;
        setLevel(Math.min(1, avg * 2.2));
        rafRef.current = requestAnimationFrame(tick);
      };
      rafRef.current = requestAnimationFrame(tick);
    } catch {
      setLevel(0);
    }

    return () => {
      if (rafRef.current !== null) cancelAnimationFrame(rafRef.current);
      if (ctx) {
        ctx.close().catch(() => {});
      }
    };
  }, [phase, stream]);

  const scale = phase === "listening" ? 1 + level * 0.24 : 1;
  const label =
    phase === "asking"
      ? "Asking question"
      : phase === "listening"
        ? "Listening"
        : phase === "thinking"
          ? "Recording answer"
          : "Thank you";

  return (
    <div className="voice-ring-wrap" aria-live="polite">
      <div
        className={`voice-ring phase-${phase}`}
        style={{ transform: `scale(${scale.toFixed(3)})` }}
      >
        <div className="voice-ring-inner" />
      </div>
      <span className="voice-ring-label">{label}</span>
    </div>
  );
}
