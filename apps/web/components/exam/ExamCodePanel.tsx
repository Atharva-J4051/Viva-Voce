"use client";

import { useEffect, useState } from "react";

interface ExamCodePanelProps {
  file: string;
  functionName?: string;
  startLine: number;
  endLine: number;
  snippet: string;
  highlightKey?: string;
}

export function ExamCodePanel({
  file,
  functionName,
  startLine,
  endLine,
  snippet,
  highlightKey,
}: ExamCodePanelProps) {
  const [sweepActive, setSweepActive] = useState(false);

  useEffect(() => {
    setSweepActive(false);
    const id = requestAnimationFrame(() => setSweepActive(true));
    return () => cancelAnimationFrame(id);
  }, [file, startLine, endLine, highlightKey]);

  const lines = snippet ? snippet.split("\n") : ["// Code snippet unavailable"];

  return (
    <section
      className="exam-code-panel"
      aria-label="Examined source code"
      onCopy={(e) => e.preventDefault()}
      onCut={(e) => e.preventDefault()}
      onContextMenu={(e) => e.preventDefault()}
    >
      <div className="exam-code-head">
        <div>
          <span className="exam-file-path">{file}</span>
          {functionName ? (
            <span className="exam-symbol-pill">{functionName}</span>
          ) : null}
        </div>
        <span className="exam-line-badge">
          Lines {startLine}–{endLine}
        </span>
      </div>

      <div className="exam-code-body">
        <pre className="exam-code-pre">
          {lines.map((line, index) => {
            const lineNum = startLine + index;
            const highlighted = lineNum >= startLine && lineNum <= endLine;
            return (
              <div
                key={`${file}-${lineNum}`}
                className={`exam-code-line${highlighted ? " is-highlighted" : ""}${
                  highlighted && sweepActive ? " sweep-on" : ""
                }`}
              >
                <span className="exam-ln">{lineNum}</span>
                <code className="exam-code-text">{line || " "}</code>
              </div>
            );
          })}
        </pre>
      </div>
    </section>
  );
}
