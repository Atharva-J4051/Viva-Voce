"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { ReactNode } from "react";
import { reportIncident, sendHeartbeat } from "../../lib/examApi";
import type { StudentExamView } from "../../lib/examTypes";

interface IntegrityGuardProps {
  exam: StudentExamView;
  tabId: string;
  liveCaption?: string;
  splitActive?: boolean;
  micPromptActiveRef: React.MutableRefObject<boolean>;
  onExamUpdate: (view: StudentExamView) => void;
  onTabConflict: (message: string) => void;
  children: ReactNode;
}

export function usePasteBlockHandler(
  onPasteBlocked: (kind: "paste" | "bulk_input", detail?: string) => void,
) {
  const [notice, setNotice] = useState<string | null>(null);

  const triggerNotice = useCallback(
    (kind: "paste" | "bulk_input", detail?: string) => {
      setNotice("Paste is turned off during the exam.");
      onPasteBlocked(kind, detail);
    },
    [onPasteBlocked],
  );

  const blockPasteProps = {
    onPaste: (e: React.ClipboardEvent) => {
      e.preventDefault();
      triggerNotice("paste", "paste_event");
    },
    onCopy: (e: React.ClipboardEvent) => {
      e.preventDefault();
    },
    onCut: (e: React.ClipboardEvent) => {
      e.preventDefault();
    },
    onDrop: (e: React.DragEvent) => {
      e.preventDefault();
      triggerNotice("paste", "drop_event");
    },
    onDragStart: (e: React.DragEvent) => {
      e.preventDefault();
    },
    onContextMenu: (e: React.MouseEvent) => {
      e.preventDefault();
    },
    onKeyDown: (e: React.KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && ["v", "c", "x"].includes(e.key.toLowerCase())) {
        e.preventDefault();
        if (e.key.toLowerCase() === "v") {
          triggerNotice("paste", "shortcut_paste");
        }
      }
    },
    onBeforeInput: (e: React.FormEvent<HTMLTextAreaElement>) => {
      const native = e.nativeEvent as InputEvent;
      if (
        native.inputType === "insertFromPaste" ||
        native.inputType === "insertFromDrop"
      ) {
        e.preventDefault();
        triggerNotice("paste", native.inputType);
      }
    },
  };

  return { pasteNotice: notice, clearPasteNotice: () => setNotice(null), blockPasteProps };
}

export function IntegrityGuard({
  exam,
  tabId,
  liveCaption,
  splitActive = false,
  micPromptActiveRef,
  onExamUpdate,
  onTabConflict,
  children,
}: IntegrityGuardProps) {
  const [narrowScreen, setNarrowScreen] = useState(false);
  const [leaveLocked, setLeaveLocked] = useState(false);
  const [leaveMessage, setLeaveMessage] = useState(
    "You left the exam screen. Return to continue.",
  );
  const [toastNotice, setToastNotice] = useState<string | null>(null);

  const leaveStartedAtRef = useRef<number | null>(null);
  const lastLeaveReportedAtRef = useRef<number>(0);

  const isActiveExam =
    exam.state === "round1" ||
    exam.state === "waiting_judge" ||
    exam.state === "not_passed" ||
    exam.state === "round2";

  // Check screen width >= 900px
  useEffect(() => {
    const check = () => {
      setNarrowScreen(window.innerWidth < 900);
    };
    check();
    window.addEventListener("resize", check);
    return () => window.removeEventListener("resize", check);
  }, []);

  // 5-second server heartbeat
  useEffect(() => {
    if (!isActiveExam) return;
    const timer = window.setInterval(async () => {
      try {
        const updated = await sendHeartbeat(exam.exam_id, tabId, liveCaption);
        onExamUpdate(updated);
      } catch (err) {
        const msg = err instanceof Error ? err.message : String(err);
        if (msg.toLowerCase().includes("another browser tab")) {
          onTabConflict(msg);
        }
      }
    }, 5000);
    return () => window.clearInterval(timer);
  }, [exam.exam_id, isActiveExam, liveCaption, onExamUpdate, onTabConflict, tabId]);

  // Global leave detection: visibilitychange, blur, fullscreenchange (500ms merge)
  useEffect(() => {
    if (!isActiveExam) return;

    const recordLeaveStart = (reason: string, type: "tab_leave" | "blur" | "fullscreen_exit") => {
      if (micPromptActiveRef.current) return;
      const now = Date.now();
      if (now - lastLeaveReportedAtRef.current < 500) {
        setLeaveLocked(true);
        return;
      }
      lastLeaveReportedAtRef.current = now;
      if (leaveStartedAtRef.current === null) {
        leaveStartedAtRef.current = now;
      }
      setLeaveMessage(reason);
      setLeaveLocked(true);

      reportIncident(exam.exam_id, {
        type,
        duration_seconds: 1,
        detail: reason,
        tab_id: tabId,
      })
        .then((updated) => onExamUpdate(updated))
        .catch(() => {});
    };

    const onVisibility = () => {
      if (document.hidden) {
        recordLeaveStart(
          "You switched away from the exam tab. Return to continue.",
          "tab_leave",
        );
      }
    };
    const onBlur = () => {
      if (splitActive || document.activeElement?.tagName === "IFRAME") return;
      recordLeaveStart(
        "The exam window lost focus. Return to continue.",
        "blur",
      );
    };
    const onFullscreen = () => {
      if (splitActive) return;
      if (!document.fullscreenElement) {
        recordLeaveStart(
          "Full screen was exited during the exam. Re-enter full screen to continue.",
          "fullscreen_exit",
        );
      }
    };

    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("blur", onBlur);
    document.addEventListener("fullscreenchange", onFullscreen);
    return () => {
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("blur", onBlur);
      document.removeEventListener("fullscreenchange", onFullscreen);
    };
  }, [exam.exam_id, isActiveExam, micPromptActiveRef, onExamUpdate, splitActive, tabId]);

  // Global copy/paste block on exam container
  useEffect(() => {
    if (!isActiveExam) return;
    const onDocPaste = (e: ClipboardEvent) => {
      e.preventDefault();
      setToastNotice("Paste is turned off during the exam.");
      reportIncident(exam.exam_id, {
        type: "paste",
        detail: "document_paste",
        tab_id: tabId,
      })
        .then((updated) => onExamUpdate(updated))
        .catch(() => {});
    };
    document.addEventListener("paste", onDocPaste);
    return () => document.removeEventListener("paste", onDocPaste);
  }, [exam.exam_id, isActiveExam, onExamUpdate, tabId]);

  const handleReturnToExam = async () => {
    if (typeof document !== "undefined" && !document.fullscreenElement) {
      try {
        await document.documentElement.requestFullscreen();
      } catch {
        // Browser may restrict fullscreen in non-gesture/automated contexts
      }
    }
    leaveStartedAtRef.current = null;
    setLeaveLocked(false);
  };

  if (narrowScreen && isActiveExam) {
    return (
      <div className="exam-lock-screen" role="alert">
        <div className="exam-lock-card">
          <h1>Laptop or desktop screen required</h1>
          <p>
            Please switch to a laptop or desktop browser (at least 900px wide) to
            take the VivaVoce examination room.
          </p>
        </div>
      </div>
    );
  }

  return (
    <div
      className="exam-integrity-shell"
      onCopy={(e) => {
        if (isActiveExam) e.preventDefault();
      }}
      onCut={(e) => {
        if (isActiveExam) e.preventDefault();
      }}
      onContextMenu={(e) => {
        if (isActiveExam) e.preventDefault();
      }}
    >
      {exam.integrity_warning ? (
        <div className="exam-integrity-banner" role="status">
          {exam.integrity_warning}
        </div>
      ) : null}

      {toastNotice ? (
        <div className="exam-toast-banner" role="alert">
          <span>{toastNotice}</span>
          <button
            type="button"
            className="exam-link-btn"
            onClick={() => setToastNotice(null)}
          >
            Dismiss
          </button>
        </div>
      ) : null}

      {children}

      {exam.paused ? (
        <div className="exam-lock-screen" role="dialog" aria-modal="true">
          <div className="exam-lock-card">
            <span className="exam-pill-red">Exam paused</span>
            <h2>Waiting for judge review</h2>
            <p>
              {exam.pause_reason ||
                "This session was paused after repeated screen leaves."}
            </p>
            <p className="exam-muted">
              Ask the judge to resume your exam from the Judge Console.
            </p>
          </div>
        </div>
      ) : leaveLocked && isActiveExam ? (
        <div className="exam-lock-screen" role="dialog" aria-modal="true">
          <div className="exam-lock-card">
            <span className="exam-pill-amber">Integrity guard</span>
            <h2>Exam window paused</h2>
            <p>{leaveMessage}</p>
            <button
              type="button"
              className="exam-primary-btn"
              onClick={handleReturnToExam}
            >
              Return to exam
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}
