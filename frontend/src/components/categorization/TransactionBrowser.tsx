import { useEffect, useState } from "react";
import { apiGet } from "../../api/client";
import type { Transaction } from "../../types";
import "./TransactionBrowser.css";

function fmt(n: number): string {
  return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

interface Props {
  categories: string[];
}

export default function TransactionBrowser({ categories }: Props) {
  const [category, setCategory] = useState("All");
  const [rows, setRows] = useState<Transaction[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    setLoading(true);
    const q =
      category === "All"
        ? "/transactions"
        : `/transactions?category=${encodeURIComponent(category)}`;
    apiGet<Transaction[]>(q).then((data) => {
      setRows(data);
      setLoading(false);
    });
  }, [category]);

  return (
    <section className="txn-browser">
      <div className="txn-browser-header">
        <h2>Transactions</h2>
        <select
          className="cat-select"
          value={category}
          onChange={(e) => setCategory(e.target.value)}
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
                  <td>{r.llm_normalized_merchant ?? r.raw_name}</td>
                  <td className="right">{fmt(r.amount)}</td>
                  <td className="text-muted">{r.llm_category ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}
