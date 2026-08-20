import { useEffect, useState } from "react";
import {
  ResponsiveContainer,
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
} from "recharts";
import { apiGet } from "../../api/client";
import type { DailySpend, BalanceHistoryPoint } from "../../types";
import "./TrendsPage.css";

function isoToLabel(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function fmt(n: number): string {
  return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

export default function TrendsPage() {
  const [spendData, setSpendData] = useState<DailySpend[]>([]);
  const [balanceData, setBalanceData] = useState<BalanceHistoryPoint[]>([]);
  const [days, setDays] = useState(30);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    const end = new Date();
    const start = new Date();
    start.setDate(end.getDate() - days);
    const s = start.toISOString().slice(0, 10);
    const e = end.toISOString().slice(0, 10);

    Promise.all([
      apiGet<DailySpend[]>(`/analytics/daily-spend?start=${s}&end=${e}`),
      apiGet<BalanceHistoryPoint[]>(`/analytics/balance-history?days=${days}`),
    ]).then(([spend, bal]) => {
      setSpendData(spend);
      setBalanceData(bal);
      setLoading(false);
    });
  }, [days]);

  const chartSpend = spendData.map((d) => ({
    date: isoToLabel(d.date),
    amount: d.amount,
  }));

  const chartBalance = balanceData.map((d) => ({
    date: isoToLabel(d.date),
    balance: d.balance,
  }));

  return (
    <div className="trends-page">
      <div className="trends-header">
        <h1>Trends</h1>
        <div className="period-selector">
          {[30, 60, 90].map((d) => (
            <button
              key={d}
              className={`period-btn${days === d ? " active" : ""}`}
              onClick={() => setDays(d)}
            >
              {d}d
            </button>
          ))}
        </div>
      </div>

      {loading ? (
        <p className="loading-text">Loading...</p>
      ) : (
        <>
          <section className="chart-section">
            <h2>Daily Spend</h2>
            {chartSpend.length === 0 ? (
              <p className="text-muted">No spend data for this period.</p>
            ) : (
              <div className="chart-container">
                <ResponsiveContainer width="100%" height={300}>
                  <AreaChart data={chartSpend}>
                    <defs>
                      <linearGradient
                        id="spendGrad"
                        x1="0"
                        y1="0"
                        x2="0"
                        y2="1"
                      >
                        <stop
                          offset="5%"
                          stopColor="var(--accent)"
                          stopOpacity={0.3}
                        />
                        <stop
                          offset="95%"
                          stopColor="var(--accent)"
                          stopOpacity={0}
                        />
                      </linearGradient>
                    </defs>
                    <CartesianGrid
                      strokeDasharray="3 3"
                      stroke="var(--border)"
                    />
                    <XAxis
                      dataKey="date"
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
                      formatter={(v: number) => [fmt(v), "Spend"]}
                    />
                    <Area
                      type="monotone"
                      dataKey="amount"
                      stroke="var(--accent)"
                      fill="url(#spendGrad)"
                      strokeWidth={2}
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            )}
          </section>

          <section className="chart-section">
            <h2>Net Worth</h2>
            {chartBalance.length === 0 ? (
              <p className="text-muted">No balance history available.</p>
            ) : (
              <div className="chart-container">
                <ResponsiveContainer width="100%" height={300}>
                  <AreaChart data={chartBalance}>
                    <defs>
                      <linearGradient
                        id="balGrad"
                        x1="0"
                        y1="0"
                        x2="0"
                        y2="1"
                      >
                        <stop
                          offset="5%"
                          stopColor="var(--success)"
                          stopOpacity={0.3}
                        />
                        <stop
                          offset="95%"
                          stopColor="var(--success)"
                          stopOpacity={0}
                        />
                      </linearGradient>
                    </defs>
                    <CartesianGrid
                      strokeDasharray="3 3"
                      stroke="var(--border)"
                    />
                    <XAxis
                      dataKey="date"
                      stroke="var(--text-dimmed)"
                      tick={{ fontSize: 12 }}
                    />
                    <YAxis
                      stroke="var(--text-dimmed)"
                      tick={{ fontSize: 12 }}
                      tickFormatter={(v: number) => `$${Math.round(v / 1000)}k`}
                    />
                    <Tooltip
                      contentStyle={{
                        background: "var(--bg-card)",
                        border: "1px solid var(--border)",
                        borderRadius: "var(--radius-sm)",
                        color: "var(--text-primary)",
                      }}
                      formatter={(v: number) => [fmt(v), "Net Worth"]}
                    />
                    <Area
                      type="monotone"
                      dataKey="balance"
                      stroke="var(--success)"
                      fill="url(#balGrad)"
                      strokeWidth={2}
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
}
