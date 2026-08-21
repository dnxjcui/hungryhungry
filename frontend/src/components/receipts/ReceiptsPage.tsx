import { useCallback, useEffect, useRef, useState } from "react";
import { apiGet, apiPost, apiFetch } from "../../api/client";
import type { Receipt } from "../../types";
import ReceiptsTable from "./ReceiptsTable";
import DuplicateCompare from "./DuplicateCompare";
import "./ReceiptsPage.css";

interface FlaggedItem {
  id: number;
  date: string | null;
  llm_merchant_name: string | null;
  item_name: string;
  price_pass1: number | null;
  price_pass2: number | null;
  price_final: number | null;
}

interface AmbiguousEntry {
  receipt: { id: number; date: string | null; merchant: string | null; total: number | null };
  candidates: { id: number; date: string; merchant: string; amount: number }[];
}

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

export default function ReceiptsPage() {
  const [receipts, setReceipts] = useState<Receipt[]>([]);
  const [flagged, setFlagged] = useState<FlaggedItem[]>([]);
  const [ambiguous, setAmbiguous] = useState<AmbiguousEntry[]>([]);
  const [duplicates, setDuplicates] = useState<DuplicatePair[]>([]);
  const [loading, setLoading] = useState(true);
  const [uploading, setUploading] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);

  const loadData = useCallback(() => {
    Promise.all([
      apiGet<Receipt[]>("/receipts"),
      apiGet<FlaggedItem[]>("/receipts/flagged-items"),
      apiGet<AmbiguousEntry[]>("/receipts/ambiguous"),
      apiGet<DuplicatePair[]>("/receipts/duplicates"),
    ]).then(([r, f, a, d]) => {
      setReceipts(r);
      setFlagged(f);
      setAmbiguous(a);
      setDuplicates(d);
      setLoading(false);
    });
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const [dupPrompt, setDupPrompt] = useState<{
    fileName: string;
    message: string;
  } | null>(null);

  const handleUpload = async () => {
    const files = fileInput.current?.files;
    if (!files || files.length === 0) return;
    setUploading(true);
    for (const file of Array.from(files)) {
      const form = new FormData();
      form.append("file", file);
      const res = await apiFetch("/receipts/upload", {
        method: "POST",
        headers: {},
        body: form,
      }) as { receipt_id?: number; duplicate?: boolean; error?: string };
      if (res.duplicate) {
        setDupPrompt({ fileName: file.name, message: res.error || "Duplicate receipt detected." });
      }
    }
    if (fileInput.current) fileInput.current.value = "";
    setUploading(false);
    loadData();
  };

  const triggerUpload = () => {
    fileInput.current?.click();
  };

  const onFileSelected = () => {
    handleUpload();
  };

  const handleCorrection = async (itemId: number, price: number) => {
    await apiPost("/receipts/save-corrections", {
      corrections: [{ item_id: itemId, correct_price: price }],
    });
    loadData();
  };

  const handleLink = async (receiptId: number, txnId: number) => {
    await apiPost(`/receipts/${receiptId}/link/${txnId}`);
    loadData();
  };

  const handleUnlink = async (receiptId: number) => {
    await apiPost(`/receipts/${receiptId}/unlink`);
    loadData();
  };

  if (loading) return <p className="loading-text">Loading...</p>;

  return (
    <div className="receipts-page">
      <h1>Receipts</h1>

      <section className="upload-section">
        <h2>Upload a Receipt</h2>
        <input
          ref={fileInput}
          type="file"
          accept=".jpg,.jpeg,.png,.heic,.heif,.pdf"
          multiple
          className="file-input-hidden"
          onChange={onFileSelected}
        />
        <button
          className="upload-btn"
          onClick={triggerUpload}
          disabled={uploading}
        >
          {uploading ? "Uploading..." : "Upload Receipt"}
        </button>
        {dupPrompt && (
          <div className="dup-prompt">
            <span>{dupPrompt.message} ({dupPrompt.fileName})</span>
            <button className="dup-dismiss" onClick={() => setDupPrompt(null)}>
              OK
            </button>
          </div>
        )}
      </section>

      {flagged.length > 0 && (
        <section className="review-section">
          <h2>Items Needing Price Review</h2>
          <p className="section-hint">
            The two OCR passes disagreed on these prices — confirm or correct.
          </p>
          <table className="review-table">
            <thead>
              <tr>
                <th>Merchant</th>
                <th>Item</th>
                <th className="right">Pass 1</th>
                <th className="right">Pass 2</th>
                <th className="right">Correct</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {flagged.map((f) => (
                <FlaggedRow
                  key={f.id}
                  item={f}
                  onSave={handleCorrection}
                />
              ))}
            </tbody>
          </table>
        </section>
      )}

      {ambiguous.length > 0 && (
        <section className="review-section">
          <h2>Ambiguous Matches</h2>
          <p className="section-hint">
            These receipts couldn't be auto-matched — pick the right transaction or leave unmatched.
          </p>
          {ambiguous.map((a) => (
            <div key={a.receipt.id} className="ambiguous-card">
              <div className="ambiguous-header">
                {a.receipt.merchant ?? "Unknown"} — {a.receipt.date} —{" "}
                {fmt(a.receipt.total)}
              </div>
              {a.candidates.length === 0 ? (
                <p className="text-muted">No candidate transactions.</p>
              ) : (
                a.candidates.map((c) => (
                  <div key={c.id} className="candidate-row">
                    <span>
                      {c.date} — {c.merchant} — {fmt(c.amount)}
                    </span>
                    <button
                      className="link-btn"
                      onClick={() => handleLink(a.receipt.id, c.id)}
                    >
                      Link
                    </button>
                  </div>
                ))
              )}
              <button
                className="unlink-btn"
                onClick={() => handleUnlink(a.receipt.id)}
              >
                Leave unmatched
              </button>
            </div>
          ))}
        </section>
      )}

      {duplicates.length > 0 && (
        <section className="review-section">
          <h2>Possible Duplicates</h2>
          <p className="section-hint">
            These look like re-uploads of already-processed receipts.
          </p>
          <DuplicateCompare duplicates={duplicates} onRefresh={loadData} />
        </section>
      )}

      <section className="all-receipts-section">
        <ReceiptsTable receipts={receipts} onRefresh={loadData} />
      </section>
    </div>
  );
}

function FlaggedRow({
  item,
  onSave,
}: {
  item: FlaggedItem;
  onSave: (id: number, price: number) => void;
}) {
  const [price, setPrice] = useState(
    item.price_final != null ? String(item.price_final) : ""
  );

  return (
    <tr>
      <td>{item.llm_merchant_name ?? "--"}</td>
      <td>{item.item_name}</td>
      <td className="right">{fmt(item.price_pass1)}</td>
      <td className="right">{fmt(item.price_pass2)}</td>
      <td className="right">
        <input
          type="number"
          step="0.01"
          className="price-input"
          value={price}
          onChange={(e) => setPrice(e.target.value)}
        />
      </td>
      <td>
        <button
          className="save-btn"
          onClick={() => {
            const p = parseFloat(price);
            if (!isNaN(p)) onSave(item.id, p);
          }}
        >
          Save
        </button>
      </td>
    </tr>
  );
}
