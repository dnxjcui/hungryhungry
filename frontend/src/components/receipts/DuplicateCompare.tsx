import { useEffect, useState } from "react";
import { apiGet, apiPost } from "../../api/client";
import ImageLightbox from "./ImageLightbox";
import "./DuplicateCompare.css";

interface DuplicatePair {
  id: number;
  date: string | null;
  llm_merchant_name: string | null;
  llm_receipt_total: number | null;
  uploaded_at: string | null;
  original_id: number;
  original_date: string | null;
  original_merchant: string | null;
  original_total: number | null;
  original_uploaded_at: string | null;
}

function fmt(n: number | null): string {
  if (n == null) return "--";
  return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

function fmtDate(d: string | null): string {
  if (!d) return "--";
  return d.slice(0, 10);
}

function fmtUpload(d: string | null): string {
  if (!d) return "";
  const date = new Date(d.replace(" ", "T"));
  if (isNaN(date.getTime())) return d;
  return date.toLocaleString("en-US", {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
  });
}

interface Props {
  duplicates: DuplicatePair[];
  onRefresh: () => void;
}

export default function DuplicateCompare({ duplicates, onRefresh }: Props) {
  const [idx, setIdx] = useState(0);
  const [lightboxSrc, setLightboxSrc] = useState<string | null>(null);
  const [lightboxPages, setLightboxPages] = useState(1);

  const pair = duplicates.length > 0 ? duplicates[idx] : null;

  useEffect(() => {
    if (!lightboxSrc || !pair) return;
    const receiptId = lightboxSrc.includes(`/${pair.original_id}/`) ? pair.original_id : pair.id;
    apiGet<{ pages: number }>(`/receipts/${receiptId}/page-count`).then(
      (r) => setLightboxPages(r.pages)
    );
  }, [lightboxSrc]);

  if (!pair) {
    return <p className="text-muted">No possible duplicates right now.</p>;
  }

  const handleConfirm = async () => {
    await apiPost(`/receipts/${pair.id}/confirm-duplicate`);
    if (duplicates.length <= 1) {
      onRefresh();
    } else {
      setIdx((i) => Math.min(i, duplicates.length - 2));
      onRefresh();
    }
  };

  const handleReject = async () => {
    await apiPost(`/receipts/${pair.id}/reject-duplicate`);
    if (duplicates.length <= 1) {
      onRefresh();
    } else {
      setIdx((i) => Math.min(i, duplicates.length - 2));
      onRefresh();
    }
  };

  return (
    <div className="dup-compare">
      <div className="dup-nav">
        <span className="dup-counter">
          {idx + 1} of {duplicates.length}
        </span>
        {duplicates.length > 1 && (
          <div className="dup-arrows">
            <button
              disabled={idx === 0}
              onClick={() => setIdx((i) => i - 1)}
            >
              &larr; Prev
            </button>
            <button
              disabled={idx >= duplicates.length - 1}
              onClick={() => setIdx((i) => i + 1)}
            >
              Next &rarr;
            </button>
          </div>
        )}
      </div>

      <div className="dup-side-by-side">
        <div className="dup-card">
          <h3>Flagged Receipt</h3>
          <div
            className="dup-image-box"
            style={{ cursor: "pointer" }}
            onClick={() => setLightboxSrc(`/api/receipts/${pair.id}/image`)}
            title="Click to enlarge"
          >
            <img
              src={`/api/receipts/${pair.id}/image`}
              alt="Flagged receipt"
              loading="lazy"
            />
          </div>
          <div className="dup-info">
            <div className="dup-merchant">
              {pair.llm_merchant_name ?? "Unknown"}
            </div>
            <div className="dup-date">
              {fmtDate(pair.date)}
            </div>
            <div className="dup-total">{fmt(pair.llm_receipt_total)}</div>
            <div className="dup-upload">
              Uploaded {fmtUpload(pair.uploaded_at)}
            </div>
          </div>
        </div>

        <div className="dup-card">
          <h3>Original Receipt</h3>
          <div
            className="dup-image-box"
            style={{ cursor: "pointer" }}
            onClick={() => setLightboxSrc(`/api/receipts/${pair.original_id}/image`)}
            title="Click to enlarge"
          >
            <img
              src={`/api/receipts/${pair.original_id}/image`}
              alt="Original receipt"
              loading="lazy"
            />
          </div>
          <div className="dup-info">
            <div className="dup-merchant">
              {pair.original_merchant ?? "Unknown"}
            </div>
            <div className="dup-date">
              {fmtDate(pair.original_date)}
            </div>
            <div className="dup-total">{fmt(pair.original_total)}</div>
            <div className="dup-upload">
              Uploaded {fmtUpload(pair.original_uploaded_at)}
            </div>
          </div>
        </div>
      </div>

      <div className="dup-actions">
        <button className="dup-btn confirm" onClick={handleConfirm}>
          Yes, it&apos;s a duplicate
        </button>
        <button className="dup-btn reject" onClick={handleReject}>
          No, keep it
        </button>
      </div>

      {lightboxSrc && (
        <ImageLightbox
          src={lightboxSrc}
          alt="Receipt"
          onClose={() => { setLightboxSrc(null); setLightboxPages(1); }}
          pageCount={lightboxPages}
        />
      )}
    </div>
  );
}
