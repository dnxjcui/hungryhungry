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

type ViewMode = "active" | "archived";
const PAGE_SIZES = [10, 25, 50];

interface Props {
  receipts: Receipt[];
  onRefresh: () => void;
}

export default function ReceiptsTable({ receipts, onRefresh }: Props) {
  const [expanded, setExpanded] = useState<Set<number>>(new Set());
  const [items, setItems] = useState<Record<number, ReceiptItem[]>>({});
  const [reprocessing, setReprocessing] = useState<Set<number>>(new Set());
  const [categoryNames, setCategoryNames] = useState<string[]>([]);
  const [viewMode, setViewMode] = useState<ViewMode>("active");
  const [pageSize, setPageSize] = useState(25);
  const [page, setPage] = useState(0);

  useEffect(() => {
    apiGet<string[]>("/categories/names").then(setCategoryNames);
  }, []);

  const filtered = viewMode === "active"
    ? receipts.filter((r) => !r.is_removed)
    : receipts.filter((r) => r.is_removed);

  const totalPages = Math.max(1, Math.ceil(filtered.length / pageSize));
  const safePage = Math.min(page, totalPages - 1);
  const paged = filtered.slice(safePage * pageSize, (safePage + 1) * pageSize);

  useEffect(() => {
    setPage(0);
  }, [viewMode, pageSize]);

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

  const handlePermanentDelete = async (id: number) => {
    await apiPost(`/receipts/${id}/confirm-duplicate`);
    onRefresh();
  };

  return (
    <div className="receipts-table-wrapper">
      <div className="receipts-toolbar">
        <div className="view-toggle">
          <select
            value={viewMode}
            onChange={(e) => setViewMode(e.target.value as ViewMode)}
            className="view-select"
          >
            <option value="active">All Receipts ({receipts.filter((r) => !r.is_removed).length})</option>
            <option value="archived">Archived / Removed ({receipts.filter((r) => r.is_removed).length})</option>
          </select>
        </div>
        <div className="pagination-controls">
          <span className="page-size-label">Show</span>
          <select
            value={pageSize}
            onChange={(e) => setPageSize(Number(e.target.value))}
            className="page-size-select"
          >
            {PAGE_SIZES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
          <button
            className="page-btn"
            disabled={safePage === 0}
            onClick={() => setPage(safePage - 1)}
          >
            &lsaquo;
          </button>
          <span className="page-info">
            {safePage + 1} / {totalPages}
          </span>
          <button
            className="page-btn"
            disabled={safePage >= totalPages - 1}
            onClick={() => setPage(safePage + 1)}
          >
            &rsaquo;
          </button>
        </div>
      </div>

      {paged.length === 0 ? (
        <p className="text-muted">
          {viewMode === "active"
            ? "No receipts uploaded yet."
            : "No archived receipts."}
        </p>
      ) : (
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
            {paged.map((r) => {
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
                        <>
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
                          <button
                            className="icon-btn danger"
                            title="Permanently delete"
                            onClick={() => handlePermanentDelete(r.id)}
                          >
                            &#128465;
                          </button>
                        </>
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
      )}
    </div>
  );
}
