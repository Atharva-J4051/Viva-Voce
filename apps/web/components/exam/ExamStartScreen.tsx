"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { createExam, createRehearsedDemoExam } from "../../lib/examApi";

interface ExamStartScreenProps {
  onOpenClassicPractice?: () => void;
}

export function ExamStartScreen({ onOpenClassicPractice }: ExamStartScreenProps) {
  const router = useRouter();
  const [repoUrl, setRepoUrl] = useState("");
  const [studentName, setStudentName] = useState("");
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const handleStartExam = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = repoUrl.trim();
    if (!cleaned || loading) return;
    setLoading(true);
    setErrorMsg(null);
    try {
      const view = await createExam(cleaned, studentName.trim() || "Student");
      router.push(`/exam?id=${encodeURIComponent(view.exam_id)}`);
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : "Could not load repository.",
      );
      setLoading(false);
    }
  };

  const handleDemo = async () => {
    if (loading) return;
    setLoading(true);
    setErrorMsg(null);
    try {
      const view = await createRehearsedDemoExam(studentName.trim() || "Demo Candidate");
      router.push(`/exam?id=${encodeURIComponent(view.exam_id)}`);
    } catch (err) {
      setErrorMsg(
        err instanceof Error ? err.message : "Could not start rehearsed demo.",
      );
      setLoading(false);
    }
  };

  return (
    <div className="start-shell">
      <header className="start-nav">
        <div className="start-brand">
          <span className="start-dot" aria-hidden="true" />
          <strong>VivaVoce AI</strong>
          <span className="start-tag">Round 2 Examination</span>
        </div>
        <nav className="start-links">
          <Link href="/judge" className="start-nav-link">
            Judge Console
          </Link>
          {onOpenClassicPractice ? (
            <button
              type="button"
              className="start-nav-btn"
              onClick={onOpenClassicPractice}
            >
              Classic Practice
            </button>
          ) : null}
        </nav>
      </header>

      <main className="start-main">
        <section className="start-hero">
          <span className="exam-round-pill">Verified Oral Code Exam</span>
          <h1>Explain your own code.</h1>
          <p className="start-lead">
            Paste a public GitHub repository link. VivaVoce reads your real
            functions with AST fact-checking, runs Round 1 screening, and opens a
            spoken Virtual Teacher viva in Round 2.
          </p>

          <form onSubmit={handleStartExam} className="start-form">
            <div className="start-fields">
              <label className="start-label">
                <span>Public GitHub repository link</span>
                <input
                  type="url"
                  className="start-input"
                  placeholder="https://github.com/owner/repository"
                  value={repoUrl}
                  onChange={(e) => setRepoUrl(e.target.value)}
                  required
                />
              </label>

              <label className="start-label start-name-field">
                <span>Candidate name</span>
                <input
                  type="text"
                  className="start-input"
                  placeholder="Your name"
                  value={studentName}
                  onChange={(e) => setStudentName(e.target.value)}
                />
              </label>
            </div>

            {errorMsg ? (
              <p className="exam-inline-err" role="alert">
                {errorMsg}
              </p>
            ) : null}

            <div className="start-cta-row">
              <button
                type="submit"
                className="exam-primary-btn"
                disabled={loading || !repoUrl.trim()}
              >
                {loading ? "Analyzing repository..." : "Start exam"}
              </button>
              <button
                type="button"
                className="exam-secondary-btn"
                disabled={loading}
                onClick={handleDemo}
              >
                Try rehearsed demo
              </button>
            </div>
          </form>

          <p className="start-rule-note">
            Your accent, grammar and pauses are not scored. Code is read statically
            and never executed.
          </p>
        </section>

        <aside className="start-sample-card" aria-label="Live marking sample">
          <div className="sample-head">
            <span className="exam-round-pill">How marking works</span>
            <span className="traffic-pill light-amber">AMBER · 6.5 / 10</span>
          </div>
          <pre className="sample-code">
{`def checkout(cart, user):
  if not user.verified:
    raise PermissionError("verify email")
  charge(user.card, cart.total)
  return True`}
          </pre>
          <p className="sample-answer">
            <strong>Candidate:</strong> &ldquo;<code>checkout</code> checks if the
            user is verified, calls <code>charge</code> with their card, and saves
            the order to Postgres.&rdquo;
          </p>
          <ul className="sample-claims">
            <li className="claim-supported">
              <strong>Supported:</strong> checks <code>user.verified</code> &amp; calls{" "}
              <code>charge</code>
            </li>
            <li className="claim-contradicted">
              <strong>Contradicted:</strong> says saves order to Postgres (no DB call
              in AST)
            </li>
          </ul>
        </aside>
      </main>
    </div>
  );
}
