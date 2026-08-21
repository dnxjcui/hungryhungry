import { useEffect, useState } from "react";
import { apiGet, apiPost } from "../../api/client";
import type { Receipt, ReceiptItem } from "../../types";
import "./ReceiptsTable.css";

function fmt(n: number | null): string {
  if (n == null) return "--";
  return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

function fmtDate(dateStr: string | null, uploadedAt: string): string {
  if (dateStr) {
    const d = new Date(dateStr);
    return d.toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
    });
  }
  return new Date(uploadedAt).toLocaleString("en-US");
}

interface Props {
  receipts: Receipt[];
  onRefresh: () => void;
}

export default function ReceiptsTable({ receipts, onRefresh }: Props) {
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [items, setItems] = useState<Record<number, ReceiptItem[]>>({});
  const [reprocessing, setReprocessing] = useState<Set<number>>(new Set());
  const [categoryNames, setCategoryNames] = useState<string[]>([]);

  useEffect(() => {
    apiGet<string[]>("/categories/names").then(setCategoryNames);
  }, []);

  const toggleExpand = async (id: number) => {
    const next = new Set(expanded);
    if (next.has(id)) {
      next.delete(id);
    } else {
      next.add(id);
      if (!items[id]) {
        const data = await apiGet<ReceiptItem[]>(`/receipts/${id}/items`);
        setItems((prev) => ({ ...prev, [id]: data }));
      }
    }
    setExpanded(next);
  };

  const handleRemove = async (id: number) => {
    await apiPost(`/receipts/${id}/remove`);
    onRefresh();
  };

  const handleReprocess = async (id: number) => {
    setReprocessing((prev) => new Set(prev).add(id));
    await apiPost(`/receipts/${id}/reprocess`);
    setReprocessing((prev) => {
      const next = new Set(prev);
      next.delete(id);
      return next;
    });
    onRefresh();
  };

  const handleItemCategory = async (
    receiptId: number,
    itemId: number,
    category: string | null,
  ) => {
    await apiPost(`/receipts/${receiptId}/items/${itemId}/category`, {
      category,
    });
    setItems((prev) => ({
      ...prev,
      [receiptId]: prev[receiptId]?.map((it) =>
        it.id === itemId ? { ...it, category } : it,
      ),
    }));
  };

  if (receipts.length === 0) {
    return <p className="text-muted">No receipts uploaded yet.</p>;
  }

  return (
    <div className="receipts-table-wrapper">
      <table className="receipts-table">
        <thead>
          <tr>
            <th className="col-chevron"></th>
            <th>Date</th>
            <th>Merchant</th>
            <th className="right">Total</th>
            <th>Processed</th>
            <th>Discrepancy</th>
            <th>Match</th>
            <th className="col-actions">Actions</th>
          </tr>
        </thead>
        <tbody>
          {receipts.map((r) => {
            const isExpanded = expanded.has(r.id);
            return (
              <>
                <tr key={r.id} className={r.is_removed ? "removed-row" : ""}>
                  <td
                    className="col-chevron"
                    onClick={() => toggleExpand(r.id)}
                  >
                    <span
                      className={`chevron ${isExpanded ? "open" : ""}`}
                    >
                      &#9654;
                    </span>
                  </td>
                  <td>
                    <div>{fmtDate(r.date, r.uploaded_at)}</div>
                    <div className="upload-time">
                      {new Date(r.uploaded_at).toLocaleTimeString("en-US", {
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </div>
                  </td>
                  <td>{r.llm_merchant_name ?? "(not processed)"}</td>
                  <td className="right">{fmt(r.llm_receipt_total)}</td>
                  <td>{r.llm_processed ? "Yes" : "No"}</td>
                  <td>{r.has_discrepancy ? "Yes" : "--"}</td>
                  <td className="match-status">{r.match_status}</td>
                  <td className="col-actions">
                    {!r.is_removed && (
                      <>
                        <button
                          className="icon-btn"
                          title="Remove receipt"
                          onClick={() => handleRemove(r.id)}
                        >
                          &#10005;
                        </button>
                        <button
                          className="icon-btn"
                          title="Reprocess receipt"
                          onClick={() => handleReprocess(r.id)}
                          disabled={reprocessing.has(r.id)}
                        >
                          {reprocessing.has(r.id) ? "..." : "↻"}
                        </button>
                      </>
                    )}
                    {r.is_removed && (
                      <button
                        className="icon-btn"
                        title="Restore receipt"
                        onClick={async () => {
                          await apiPost(`/receipts/${r.id}/restore`);
                          onRefresh();
                        }}
                      >
                        &#8634;
                      </button>
                    )}
                  </td>
                </tr>
                {isExpanded && (
                  <tr key={`${r.id}-items`} className="items-row">
                    <td colSpan={8}>
                      <div className="items-panel">
                        {items[r.id] ? (
                          items[r.id].length > 0 ? (
                            <table className="items-subtable">
                              <thead>
                                <tr>
                                  <th>Item</th>
                                  <th>Category</th>
                                  <th className="right">Price</th>
                                  <th>Qty</th>
                                  <th>Status</th>
                                </tr>
                              </thead>
                              <tbody>
                                {items[r.id].map((item) => (
                                  <tr key={item.id}>
                                    <td>{item.item_name}</td>
                                    <td>
                                      <select
                                        className="item-category-select"
                                        value={item.category ?? ""}
                                        onChange={(e) =>
                                          handleItemCategory(
                                            r.id,
                                            item.id,
                                            e.target.value || null,
                                          )
                                        }
                                      >
                                        <option value="">--</option>
                                        {categoryNames.map((c) => (
                                          <option key={c} value={c}>
                                            {c}
                                          </option>
                                        ))}
                                      </select>
                                    </td>
                                    <td className="right">
                                      {fmt(item.price_final)}
                                    </td>
                                    <td>{item.quantity}</td>
                                    <td className="text-muted">
                                      {item.verification_status}
                                    </td>
                                  </tr>
                                ))}
                              </tbody>
                            </table>
                          ) : (
                            <p className="text-muted">
                              Not processed yet.
                            </p>
                          )
                        ) : (
                          <p className="text-muted">Loading...</p>
                        )}
                      </div>
                    </td>
                  </tr>
                )}
              </>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
