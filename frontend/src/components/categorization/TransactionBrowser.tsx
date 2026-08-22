import { useEffect, useState } from "react";
import { apiGet, apiPost } from "../../api/client";
import type { Transaction } from "../../types";
import "./TransactionBrowser.css";

function fmt(n: number): string {
  return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

interface Props {
  categories: string[];
  onRefresh: () => void;
}

const TXN_PAGE_SIZES = [10, 25, 50];

export default function TransactionBrowser({ categories, onRefresh }: Props) {
  const [filter, setFilter] = useState("All");
  const [rows, setRows] = useState<Transaction[]>([]);
  const [loading, setLoading] = useState(false);
  const [pageSize, setPageSize] = useState(25);
  const [page, setPage] = useState(0);
  const [normalizing, setNormalizing] = useState(false);
  const [normalizeResult, setNormalizeResult] = useState("");
  const [normalizeFeed, setNormalizeFeed] = useState<string[]>([]);
  const [normalizeProgress, setNormalizeProgress] = useState<{done: number; total: number} | null>(null);

  const loadTxns = () => {
    setLoading(true);
    const q =
      filter === "All"
        ? "/transactions"
        : `/transactions?category=${encodeURIComponent(filter)}`;
    apiGet<Transaction[]>(q).then((data) => {
      setRows(data);
      setLoading(false);
    });
  };

  useEffect(() => {
    setPage(0);
    loadTxns();
  }, [filter]);

  const handleCategoryChange = async (
    txn: Transaction,
    newCategory: string,
  ) => {
    const merchant = txn.llm_normalized_merchant ?? txn.raw_name;
    await apiPost("/merchant-rules", {
      merchant_name: merchant,
      category: newCategory,
    });
    loadTxns();
    onRefresh();
  };

  const handleNormalize = () => {
    setNormalizing(true);
    setNormalizeResult("");
    setNormalizeFeed([]);
    setNormalizeProgress(null);

    fetch("/api/transactions/renormalize-merchants", { method: "POST" })
      .then((res) => {
        const reader = res.body?.getReader();
        const decoder = new TextDecoder();
        let buffer = "";

        function processChunk(): Promise<void> {
          return reader!.read().then(({ done, value }) => {
            if (done) return;
            buffer += decoder.decode(value, { stream: true });
            const lines = buffer.split("\n");
            buffer = lines.pop() || "";
            for (const line of lines) {
              if (!line.startsWith("data: ")) continue;
              try {
                const d = JSON.parse(line.slice(6));
                if (d.finished) {
                  setNormalizeResult(
                    d.updated > 0
                      ? `Normalized ${d.updated} merchant name${d.updated === 1 ? "" : "s"}`
                      : "All merchant names already look clean",
                  );
                  if (d.updated > 0) loadTxns();
                  setNormalizing(false);
                  setNormalizeProgress(null);
                  return;
                }
                setNormalizeProgress({ done: d.done, total: d.total });
                if (d.normalized) {
                  setNormalizeFeed((prev) => [`${d.raw} → ${d.normalized}`, ...prev].slice(0, 8));
                }
              } catch { /* ignore parse errors */ }
            }
            return processChunk();
          });
        }

        return processChunk();
      })
      .catch(() => {
        setNormalizeResult("Failed to normalize merchants");
        setNormalizing(false);
      });
  };

  return (
    <section className="txn-browser">
      <div className="txn-browser-header">
        <h2>Transactions</h2>
        <div className="txn-header-actions">
          <button
            className="tf-btn"
            onClick={handleNormalize}
            disabled={normalizing}
            title="Re-run LLM merchant name normalization on raw-looking names"
          >
            {normalizing ? "Normalizing..." : "Re-normalize Merchants"}
          </button>
          {normalizeResult && (
            <span className="text-muted normalize-result">{normalizeResult}</span>
          )}
          {normalizing && normalizeProgress && (
            <span className="text-muted normalize-result">
              {normalizeProgress.done}/{normalizeProgress.total}
            </span>
          )}
        </div>
        <select
          className="cat-select"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        >
          <option value="All">All</option>
          {categories.map((c) => (
            <option key={c} value={c}>
              {c}
            </option>
          ))}
          <option value="Uncategorized">Uncategorized</option>
        </select>
      </div>

      {normalizeFeed.length > 0 && (
        <div className="normalize-feed">
          {normalizing && normalizeProgress && (
            <div className="normalize-bar-track">
              <div
                className="normalize-bar-fill"
                style={{ width: `${Math.round((normalizeProgress.done / normalizeProgress.total) * 100)}%` }}
              />
            </div>
          )}
          {normalizeFeed.map((line, i) => (
            <div key={i} className="normalize-feed-line">{line}</div>
          ))}
        </div>
      )}

      {loading ? (
        <p className="loading-text">Loading...</p>
      ) : rows.length === 0 ? (
        <p className="text-muted">No transactions in this category.</p>
      ) : (
        <div className="txn-table-wrapper">
          <div className="txn-pagination">
            <div className="txn-page-size">
              <span className="text-muted">Show</span>
              <select
                value={pageSize}
                onChange={(e) => { setPageSize(Number(e.target.value)); setPage(0); }}
                className="txn-page-size-select"
              >
                {TXN_PAGE_SIZES.map((s) => (
                  <option key={s} value={s}>{s}</option>
                ))}
              </select>
            </div>
            <div className="txn-page-nav">
              <button
                className="txn-page-btn"
                disabled={page === 0}
                onClick={() => setPage(page - 1)}
              >
                &lsaquo;
              </button>
              <span className="text-muted">
                {page + 1} / {Math.max(1, Math.ceil(rows.length / pageSize))}
              </span>
              <button
                className="txn-page-btn"
                disabled={page >= Math.ceil(rows.length / pageSize) - 1}
                onClick={() => setPage(page + 1)}
              >
                &rsaquo;
              </button>
            </div>
          </div>
          <table className="txn-table">
            <thead>
              <tr>
                <th>Date</th>
                <th>Merchant</th>
                <th className="right">Amount</th>
                <th>Category</th>
              </tr>
            </thead>
            <tbody>
              {rows.slice(page * pageSize, (page + 1) * pageSize).map((r) => (
                <tr key={r.id}>
                  <td className="text-muted">{r.date}</td>
                  <td>
                    {r.llm_normalized_merchant ?? r.raw_name}
                    {r.llm_normalized_merchant && r.llm_normalized_merchant !== r.raw_name && (
                      <span className="raw-name-hint"> ({r.raw_name})</span>
                    )}
                  </td>
                  <td className="right">{fmt(r.amount)}</td>
                  <td>
                    {r.matched_receipt_id ? (
                      <span
                        className="cat-cell-receipt"
                        title="Category set by receipt items"
                      >
                        {r.llm_category ?? "—"}
                      </span>
                    ) : (
                      <select
                        className="cat-cell-select"
                        value={r.llm_category ?? ""}
                        onChange={(e) =>
                          handleCategoryChange(r, e.target.value)
                        }
                      >
                        <option value="" disabled>
                          —
                        </option>
                        {categories.map((c) => (
                          <option key={c} value={c}>
                            {c}
                          </option>
                        ))}
                      </select>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
