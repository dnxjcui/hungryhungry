import { useEffect, useState } from "react";
import {
  ResponsiveContainer,
  BarChart,
  Bar,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
} from "recharts";
import { apiGet } from "../../api/client";
import "./IncomePage.css";

interface IncomeEntry {
  date: string;
  amount: number;
  source: string;
  notes: string;
}

function fmt(n: number): string {
  return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

function fmtDate(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString("en-US", {
    year: "numeric",
    month: "short",
    day: "numeric",
  });
}

function monthLabel(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString("en-US", { year: "2-digit", month: "short" });
}

export default function IncomePage() {
  const [entries, setEntries] = useState<IncomeEntry[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    apiGet<IncomeEntry[]>("/analytics/income-schedule").then((data) => {
      setEntries(data);
      setLoading(false);
    });
  }, []);

  const today = new Date().toISOString().slice(0, 10);
  const past = entries.filter((e) => e.date.slice(0, 10) <= today);
  const upcoming = entries.filter((e) => e.date.slice(0, 10) > today);
  const totalPast = past.reduce((s, e) => s + e.amount, 0);
  const totalUpcoming = upcoming.reduce((s, e) => s + e.amount, 0);
  const totalAll = entries.reduce((s, e) => s + e.amount, 0);

  const monthlyMap: Record<string, number> = {};
  for (const e of entries) {
    const key = e.date.slice(0, 7);
    monthlyMap[key] = (monthlyMap[key] || 0) + e.amount;
  }
  const chartData = Object.entries(monthlyMap)
    .sort()
    .map(([month, amount]) => ({
      month: monthLabel(month + "-01"),
      amount,
      isPast: month <= today.slice(0, 7),
    }));

  return (
    <div className="income-page">
      <div className="income-header">
        <h1>Income</h1>
        <div className="income-summary-cards">
          <div className="income-stat">
            <span className="income-stat-label">Received YTD</span>
            <span className="income-stat-value">{fmt(totalPast)}</span>
          </div>
          <div className="income-stat">
            <span className="income-stat-label">Upcoming</span>
            <span className="income-stat-value">{fmt(totalUpcoming)}</span>
          </div>
          <div className="income-stat">
            <span className="income-stat-label">Annual Total</span>
            <span className="income-stat-value">{fmt(totalAll)}</span>
          </div>
        </div>
      </div>

      {loading ? (
        <p className="loading-text">Loading...</p>
      ) : entries.length === 0 ? (
        <div className="income-empty">
          <p className="text-muted">
            No income schedule found. Add entries to{" "}
            <code>data/income_schedule.csv</code> with columns: date, amount,
            source, notes.
          </p>
        </div>
      ) : (
        <>
          <section className="chart-section">
            <h2>Monthly Income</h2>
            <div className="chart-container">
              <ResponsiveContainer width="100%" height={260}>
                <BarChart data={chartData}>
                  <CartesianGrid
                    strokeDasharray="3 3"
                    stroke="var(--border)"
                  />
                  <XAxis
                    dataKey="month"
                    stroke="var(--text-dimmed)"
                    tick={{ fontSize: 12 }}
                  />
                  <YAxis
                    stroke="var(--text-dimmed)"
                    tick={{ fontSize: 12 }}
                    tickFormatter={(v: number) => `$${v}`}
                  />
                  <Tooltip
                    contentStyle={{
                      background: "var(--bg-card)",
                      border: "1px solid var(--border)",
                      borderRadius: "var(--radius-sm)",
                      color: "var(--text-primary)",
                    }}
                    formatter={(v: number) => [fmt(v), "Income"]}
                  />
                  <Bar
                    dataKey="amount"
                    fill="var(--success)"
                    radius={[4, 4, 0, 0]}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </section>

          <section className="income-table-section">
            <h2>Payment Schedule</h2>
            <div className="income-table-wrap">
              <table className="income-table">
                <thead>
                  <tr>
                    <th>Date</th>
                    <th>Amount</th>
                    <th>Source</th>
                    <th>Notes</th>
                    <th>Status</th>
                  </tr>
                </thead>
                <tbody>
                  {entries.map((e, i) => {
                    const isPast = e.date.slice(0, 10) <= today;
                    return (
                      <tr
                        key={i}
                        className={isPast ? "income-row past" : "income-row upcoming"}
                      >
                        <td>{fmtDate(e.date)}</td>
                        <td className="income-amount">{fmt(e.amount)}</td>
                        <td>{e.source}</td>
                        <td className="income-notes">{e.notes}</td>
                        <td>
                          <span
                            className={`income-badge ${isPast ? "received" : "pending"}`}
                          >
                            {isPast ? "Received" : "Upcoming"}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </div>
  );
}
