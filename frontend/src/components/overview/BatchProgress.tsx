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

    return (
      <div className="batch-progress">
        <div className="progress-header">
          {isLoading
            ? "Loading model into memory..."
            : `Categorizing... ${snap.done}/${snap.total}`}
        </div>
        <div className="progress-bar-track">
          <div
            className="progress-bar-fill"
            style={{ width: `${isLoading ? 0 : pct}%` }}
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
