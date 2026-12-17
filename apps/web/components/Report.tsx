import type { Report } from "@/lib/types";
import CodeViewer from "./CodeViewer";
import { tierLabel } from "./Viva";

const DIMENSIONS = ["conceptual_clarity", "architectural_reasoning", "code_comprehension", "edge_case_awareness"];

export default function ReportView({ report, repoName, onRestart }:
  { report: Report; repoName: string; onRestart: () => void }) {
  const lists: [string, string[] | undefined][] = [
    ["Strengths", report.strengths],
    ["To work on", report.improvement_areas],
    ["Limitations", report.limitations],
  ];
  return (
    <div className="report">
      <div className="title">
        <div>
          <h1>Viva report for {repoName}</h1>
          {report.overall_summary && <p>{report.overall_summary}</p>}
        </div>
        <div className="report-actions">
          <button type="button" className="secondary" onClick={() => window.print()}>Print / Save PDF</button>
          <button className="secondary" onClick={onRestart}>Try another repository</button>
        </div>
      </div>

      <ul className="rubric" aria-label="Rubric scores">
        {DIMENSIONS.map((key) => {
          const item = report.rubric.find((r) => r.dimension.toLowerCase().replace(/ /g, "_") === key);
          const valid = item && item.score >= 0 && item.score <= 4;
          return (
            <li key={key}>
              <h2>{item?.label || tierLabel(key)}</h2>
              <p className="score">{valid ? <><b>{item.score}</b> out of 4</> : "Not scored"}</p>
              <span className="meter" aria-hidden="true">
                {[1, 2, 3, 4].map((n) => <i key={n} className={valid && n <= item.score ? "on" : ""} />)}
              </span>
              <p>{item?.reason ?? "The server did not return this score."}</p>
              {!!item?.transcript_turn_ids?.length && <p className="muted">From answers {item.transcript_turn_ids.join(", ")}</p>}
              {!!item?.evidence_ids?.length && <p className="muted">Code references {item.evidence_ids.join(", ")}</p>}
            </li>
          );
        })}
      </ul>

      <section className="sheet">
        <h2>Transcript</h2>
        {report.transcript.map((t) => (
          <article className={t.is_follow_up ? "turn follow" : "turn"} key={t.turn_id}>
            <h3>{t.turn_id}: {t.is_follow_up && "Follow-up: "}{t.question}</h3>
            <p>{t.answer}</p>
            {t.comprehension_summary && <p className="muted">{t.comprehension_summary}</p>}
          </article>
        ))}
      </section>

      <section>
        <h2>Code referred to</h2>
        <div className="refs">
          {report.evidence.map((e) => (
            <div key={e.evidence_id}>
              <p className="muted">{e.evidence_id}</p>
              {e.snippet ? (
                <CodeViewer evidence={e} />
              ) : (
                <p className="path">
                  {e.file_path}, {e.symbol}, lines {e.start_line} to {e.end_line}
                </p>
              )}
            </div>
          ))}
        </div>
      </section>

      <section className="sheet">
        {lists.map(([title, items]) =>
          items?.length ? (
            <div key={title}>
              <h2>{title}</h2>
              <ul>{items.map((x) => <li key={x}>{x}</li>)}</ul>
            </div>
          ) : null,
        )}
        <p className="notice">
          {report.human_review_note ?? "Automated feedback is assistive and should be reviewed by a human."}
        </p>
      </section>
    </div>
  );
}
