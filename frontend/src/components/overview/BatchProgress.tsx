import { useEffect, useRef, useState } from "react";
import { apiPost } from "../../api/client";
import type { BatchSnapshot } from "../../types";
import "./BatchProgress.css";

export default function BatchProgress() {
  const [snap, setSnap] = useState<BatchSnapshot | null>(null);
  const esRef = useRef<EventSource | null>(null);

  useEffect(() => {
    const es = new EventSource("/api/batch/stream");
    esRef.current = es;
    es.onmessage = (e) => {
      const data: BatchSnapshot = JSON.parse(e.data);
      setSnap(data);
      if (!data.running && (data.summary || data.error)) {
        es.close();
      }
    };
    es.onerror = () => es.close();
    return () => es.close();
  }, []);

  if (!snap) return null;

  if (snap.running) {
    const pct =
      snap.total > 0 ? Math.round((snap.done / snap.total) * 100) : 0;
    const isLoading = snap.done === 0 && snap.total > 0;
    const stepLabel = snap.step || "Starting batch";

    let headerText: string;
    if (isLoading) {
      headerText = "Loading model into memory...";
    } else if (snap.total > 0) {
      headerText = `${stepLabel}... ${snap.done}/${snap.total}`;
    } else {
      headerText = `${stepLabel}...`;
    }

    return (
      <div className="batch-progress">
        <div className="progress-header">{headerText}</div>
        <div className="progress-bar-track">
          <div
            className={`progress-bar-fill${snap.total === 0 && !isLoading ? " indeterminate" : ""}`}
            style={{ width: `${isLoading ? 0 : snap.total > 0 ? pct : 100}%` }}
          />
        </div>
        {snap.feed.length > 0 && (
          <div className="progress-feed">
            {snap.feed.slice(0, 8).map((line, i) => (
              <div key={i} className="feed-line">
                {line}
              </div>
            ))}
          </div>
        )}
      </div>
    );
  }

  if (snap.error) {
    return (
      <div className="batch-result batch-error">
        <span>Batch failed: {snap.error}</span>
        <button className="dismiss-btn" onClick={() => apiPost("/batch/clear").then(() => setSnap(null))}>
          Dismiss
        </button>
      </div>
    );
  }

  if (snap.summary) {
    const s = snap.summary;
    return (
      <div className="batch-result batch-success">
        <span>
          Done — {s.transactions_categorized} categorized, {s.receipts_ocrd} OCR'd,{" "}
          {s.receipts_parsed} parsed, {s.receipts_matched} matched
          {s.errors && s.errors.length > 0 && ` (${s.errors.length} error(s))`}
        </span>
        <button className="dismiss-btn" onClick={() => apiPost("/batch/clear").then(() => setSnap(null))}>
          Dismiss
        </button>
      </div>
    );
  }

  return null;
}
