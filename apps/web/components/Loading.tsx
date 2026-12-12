"use client";
import { useEffect, useState } from "react";

export default function Loading({ url, onCancel }: { url: string; onCancel: () => void }) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, []);

  return (
    <section className="sheet narrow">
      <h1>Reading your repository</h1>
      <p className="path">{url}</p>
      <div className="progress" role="progressbar" aria-label="Analyzing repository"><i /></div>
      <p role="status">Cloning the code and finding important functions.</p>
      <p className="muted">{seconds} seconds so far. Larger repositories take longer.</p>
      <button className="secondary" onClick={onCancel}>Cancel</button>
    </section>
  );
}
