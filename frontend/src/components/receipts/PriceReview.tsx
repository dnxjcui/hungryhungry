import { useEffect, useState } from "react";
import { apiGet, apiPost } from "../../api/client";
import ImageLightbox from "./ImageLightbox";
import "./PriceReview.css";

interface FlaggedItem {
  id: number;
  receipt_id: number;
  date: string | null;
  llm_merchant_name: string | null;
  item_name: string;
  price_pass1: number | null;
  price_pass2: number | null;
  price_final: number | null;
}

function fmt(n: number | null): string {
  if (n == null) return "--";
  return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

interface Props {
  items: FlaggedItem[];
  onRefresh: () => void;
}

export default function PriceReview({ items, onRefresh }: Props) {
  const [idx, setIdx] = useState(0);
  const [price, setPrice] = useState("");
  const [saving, setSaving] = useState(false);
  const [lightbox, setLightbox] = useState(false);
  const [pageCount, setPageCount] = useState(1);
  const [itemPage, setItemPage] = useState(0);

  const item = items.length > 0 ? items[idx] : null;

  useEffect(() => {
    if (!item) return;
    apiGet<{ pages: number }>(`/receipts/${item.receipt_id}/page-count`).then(
      (r) => setPageCount(r.pages)
    );
    apiGet<{ page: number }>(
      `/receipts/${item.receipt_id}/item-page/${item.id}`
    ).then((r) => setItemPage(r.page));
  }, [item?.receipt_id, item?.id]);

  if (!item) {
    return <p className="text-muted">No items need price review.</p>;
  }

  const displayPrice = price || (item.price_final != null ? String(item.price_final) : "");

  const goTo = (i: number) => {
    setIdx(i);
    const next = items[i];
    setPrice(next.price_final != null ? String(next.price_final) : "");
  };

  const handleSave = async (finalPrice: number) => {
    setSaving(true);
    await apiPost("/receipts/save-corrections", {
      corrections: [{ item_id: item.id, correct_price: finalPrice }],
    });
    setSaving(false);
    if (items.length <= 1) {
      onRefresh();
    } else {
      const nextIdx = Math.min(idx, items.length - 2);
      onRefresh();
      setIdx(nextIdx);
      setPrice("");
    }
  };

  const previewPage = pageCount > 1 ? itemPage : 0;

  return (
    <div className="price-review">
      <div className="pr-nav">
        <span className="pr-counter">
          {idx + 1} of {items.length}
        </span>
        {items.length > 1 && (
          <div className="pr-arrows">
            <button disabled={idx === 0} onClick={() => goTo(idx - 1)}>
              &larr; Prev
            </button>
            <button disabled={idx >= items.length - 1} onClick={() => goTo(idx + 1)}>
              Next &rarr;
            </button>
          </div>
        )}
      </div>

      <div className="pr-layout">
        <div className="pr-image-card">
          <div
            className="pr-image-box pr-clickable"
            onClick={() => setLightbox(true)}
            title="Click to enlarge"
          >
            <img
              src={`/api/receipts/${item.receipt_id}/image?page=${previewPage}`}
              alt="Receipt"
              loading="lazy"
            />
          </div>
          <div className="pr-receipt-info">
            <span className="pr-merchant">{item.llm_merchant_name ?? "Unknown"}</span>
            <span className="pr-date">{item.date ?? "--"}</span>
          </div>
          {pageCount > 1 && (
            <div className="pr-page-hint">
              Showing page {previewPage + 1} of {pageCount} — click to browse all
            </div>
          )}
        </div>

        <div className="pr-detail-card">
          <div className="pr-item-name">{item.item_name}</div>

          <div className="pr-prices">
            <div className="pr-price-row">
              <span className="pr-label">Pass 1</span>
              <button
                className="pr-price-btn"
                onClick={() => {
                  if (item.price_pass1 != null) handleSave(item.price_pass1);
                }}
                disabled={item.price_pass1 == null || saving}
              >
                {fmt(item.price_pass1)}
              </button>
            </div>
            <div className="pr-price-row">
              <span className="pr-label">Pass 2</span>
              <button
                className="pr-price-btn"
                onClick={() => {
                  if (item.price_pass2 != null) handleSave(item.price_pass2);
                }}
                disabled={item.price_pass2 == null || saving}
              >
                {fmt(item.price_pass2)}
              </button>
            </div>
          </div>

          <div className="pr-manual">
            <span className="pr-label">Other</span>
            <input
              type="number"
              step="0.01"
              className="pr-input"
              placeholder="Enter price"
              value={displayPrice}
              onChange={(e) => setPrice(e.target.value)}
            />
            <button
              className="pr-save-btn"
              disabled={saving}
              onClick={() => {
                const p = parseFloat(price || displayPrice);
                if (!isNaN(p)) handleSave(p);
              }}
            >
              Save
            </button>
          </div>
        </div>
      </div>

      {lightbox && (
        <ImageLightbox
          src={`/api/receipts/${item.receipt_id}/image`}
          alt={`Receipt from ${item.llm_merchant_name ?? "Unknown"}`}
          onClose={() => setLightbox(false)}
          pageCount={pageCount}
          initialPage={itemPage}
        />
      )}
    </div>
  );
}
