import type { AnalyzeResponse } from "@/lib/types";
import { SUPPORTED_LANGUAGES } from "@/lib/validate";

interface Props { analysis: AnalyzeResponse; supported: boolean; busy: boolean; onStart: () => void }

export default function Analysis({ analysis, supported, busy, onStart }: Props) {
  const skipped = analysis.languages.filter((l) => !SUPPORTED_LANGUAGES.includes(l.toLowerCase()));
  return (
    <>
      <div className="title">
        <div>
          <h1>{analysis.repo_name}</h1>
          <ul className="tags" aria-label="Detected languages">
            {analysis.languages.map((l) => <li key={l}>{l}</li>)}
          </ul>
        </div>
        {supported && (
          <button className="primary" onClick={onStart} disabled={busy}>
            {busy ? "Preparing questions…" : "Start viva"}
          </button>
        )}
      </div>

      {!supported && (
        <div className="error" role="alert">
          <strong>No supported code found</strong>
          <span>This version reads Python, JavaScript and TypeScript. Try another repository.</span>
        </div>
      )}
      {supported && skipped.length > 0 && (
        <p className="notice">Not analyzed: {skipped.join(", ")}. Questions will not cover these files.</p>
      )}

      {supported && (
        <div className="columns">
          <section>
            <h2>Code you may be asked about</h2>
            {analysis.hotspots.length === 0 && <p>No key functions were picked out.</p>}
            <ul className="hotspots">
              {analysis.hotspots.map((h) => (
                <li key={`${h.file_path}:${h.start_line}:${h.symbol}`}>
                  <h3>{h.symbol}</h3>
                  <p>{h.reason}</p>
                  <span className="path">{h.file_path}, lines {h.start_line} to {h.end_line}</span>
                </li>
              ))}
            </ul>
          </section>
          <section>
            <h2>Files read</h2>
            <ul className="files">
              {analysis.files.map((f) => (
                <li key={f.path}>
                  <span className="path">{f.path}</span>
                  <ul>
                    {f.functions.map((fn) => (
                      <li key={`${fn.name}:${fn.start_line}`}>
                        {fn.name} <span className="muted">lines {fn.start_line} to {fn.end_line}</span>
                      </li>
                    ))}
                  </ul>
                </li>
              ))}
            </ul>
          </section>
        </div>
      )}
    </>
  );
}
