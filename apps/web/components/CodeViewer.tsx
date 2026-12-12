import type { Evidence } from "@/lib/types";
import { hasValidRange } from "@/lib/validate";

export default function CodeViewer({ evidence }: { evidence: Evidence }) {
  const valid = hasValidRange(evidence);
  const lines = evidence.snippet.replace(/\n$/, "").split("\n");
  return (
    <figure className="code">
      <figcaption>
        <span className="path">{evidence.file_path}</span>
        <span>
          {evidence.symbol}
          {valid && `, lines ${evidence.start_line} to ${evidence.end_line}`}
        </span>
      </figcaption>
      <pre tabIndex={0} aria-label={`Code from ${evidence.file_path}`}>
        <code>
          {lines.map((line, i) => (
            <span key={i} className={valid ? "line lit" : "line"} style={{ animationDelay: `${i * 45}ms` }}>
              {valid && <span className="no" aria-hidden="true">{evidence.start_line + i}</span>}
              <span className="src">{line || " "}</span>
            </span>
          ))}
        </code>
      </pre>
      {!valid && (
        <p className="warn">
          Line numbers from the server do not match this snippet, so no lines are highlighted.
        </p>
      )}
    </figure>
  );
}
