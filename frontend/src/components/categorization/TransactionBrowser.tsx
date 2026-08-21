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

export default function TransactionBrowser({ categories, onRefresh }: Props) {
  const [filter, setFilter] = useState("All");
  const [rows, setRows] = useState<Transaction[]>([]);
  const [loading, setLoading] = useState(false);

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

  return (
    <section className="txn-browser">
      <div className="txn-browser-header">
        <h2>Transactions</h2>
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
          <option value="Mixed Category">Mixed Category</option>
          <option value="Uncategorized">Uncategorized</option>
        </select>
      </div>

      {loading ? (
        <p className="loading-text">Loading...</p>
      ) : rows.length === 0 ? (
        <p className="text-muted">No transactions in this category.</p>
      ) : (
        <div className="txn-table-wrapper">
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
              {rows.map((r) => (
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
