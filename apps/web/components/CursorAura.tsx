"use client";
import { useEffect, useRef } from "react";

const INTERACTIVE_SELECTOR =
  "a, button, input, textarea, summary, .analyze-dock, .steps li, .hotspots li, .rubric li";

/**
 * Page-wide interactive cursor spotlight & subtle luxury ring follower.
 * Updates CSS variables directly on the host `.app` element via rAF to avoid React re-renders.
 */
export default function CursorAura({ hostRef }: { hostRef: React.RefObject<HTMLDivElement | null> }) {
  const ringRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    if (window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) return;
    if (window.matchMedia?.("(pointer: coarse)").matches) return;

    let targetX = window.innerWidth / 2;
    let targetY = window.innerHeight * 0.42;
    let currentX = targetX;
    let currentY = targetY;
    let ringX = targetX;
    let ringY = targetY;
    let active = false;
    let hovering = false;
    let frame = 0;

    const onMove = (e: PointerEvent) => {
      targetX = e.clientX;
      targetY = e.clientY;
      active = true;
      const hit = (e.target as Element | null)?.closest?.(INTERACTIVE_SELECTOR);
      hovering = Boolean(hit);
    };

    const onLeave = () => {
      active = false;
      hovering = false;
      host.dataset.cursorActive = "false";
    };

    const tick = () => {
      frame = requestAnimationFrame(tick);
      currentX += (targetX - currentX) * 0.14;
      currentY += (targetY - currentY) * 0.14;
      ringX += (targetX - ringX) * 0.24;
      ringY += (targetY - ringY) * 0.24;

      const w = window.innerWidth || 1;
      const h = window.innerHeight || 1;
      const nx = (currentX / w - 0.5) * 2;
      const ny = (currentY / h - 0.5) * 2;

      host.style.setProperty("--cursor-x", `${currentX.toFixed(1)}px`);
      host.style.setProperty("--cursor-y", `${currentY.toFixed(1)}px`);
      host.style.setProperty("--cursor-nx", nx.toFixed(4));
      host.style.setProperty("--cursor-ny", ny.toFixed(4));
      host.dataset.cursorActive = active ? "true" : "false";

      const ring = ringRef.current;
      if (ring) {
        ring.style.transform = `translate3d(${ringX.toFixed(1)}px, ${ringY.toFixed(1)}px, 0) translate(-50%, -50%) scale(${hovering ? 1.45 : 1})`;
        ring.dataset.active = active ? "true" : "false";
        ring.dataset.hover = hovering ? "true" : "false";
      }
    };

    window.addEventListener("pointermove", onMove, { passive: true });
    document.addEventListener("mouseleave", onLeave);
    frame = requestAnimationFrame(tick);

    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("pointermove", onMove);
      document.removeEventListener("mouseleave", onLeave);
    };
  }, [hostRef]);

  return (
    <>
      <div className="cursor-aura" aria-hidden="true" />
      <div className="cursor-ring" ref={ringRef} aria-hidden="true" />
    </>
  );
}
