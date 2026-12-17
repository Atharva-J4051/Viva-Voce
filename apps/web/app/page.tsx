"use client";

import { useState } from "react";
import App from "@/components/App";
import { ExamStartScreen } from "@/components/exam/ExamStartScreen";

export default function Page() {
  const [classicMode, setClassicMode] = useState(false);

  if (classicMode) {
    return (
      <div>
        <div className="classic-switch-bar">
          <button
            type="button"
            className="start-nav-btn"
            onClick={() => setClassicMode(false)}
          >
            ← Back to Round 2 Examination Room
          </button>
        </div>
        <App />
      </div>
    );
  }

  return <ExamStartScreen onOpenClassicPractice={() => setClassicMode(true)} />;
}
