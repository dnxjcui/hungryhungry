import { useEffect, useState } from "react";
import {
  ResponsiveContainer,
  ComposedChart,
  Area,
  Line,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ReferenceLine,
} from "recharts";
import { apiGet } from "../../api/client";
import type { ProjectionPoint } from "../../types";
import "./ProjectionsPage.css";

function isoToLabel(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function fmt(n: number): string {
  return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

export default function ProjectionsPage() {
  const [data, setData] = useState<ProjectionPoint[]>([]);
  const [daysAhead, setDaysAhead] = useState(30);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    setLoading(true);
    apiGet<ProjectionPoint[]>(
      `/analytics/projection?days_ahead=${daysAhead}`
    ).then((pts) => {
      setData(pts);
      setLoading(false);
    });
  }, [daysAhead]);

  const chartData = data.map((p) => ({
    date: isoToLabel(p.date),
    rawDate: p.date,
    actual: p.is_projected ? null : p.balance,
    projected: p.is_projected ? p.balance : null,
  }));

  const boundaryIdx = chartData.findIndex((d) => d.projected !== null);
  if (boundaryIdx > 0) {
    chartData[boundaryIdx - 1].projected =
      chartData[boundaryIdx - 1].actual;
  }

  const todayLabel =
    boundaryIdx > 0 ? chartData[boundaryIdx - 1].date : undefined;

  return (
    <div className="projections-page">
      <div className="projections-header">
        <h1>Projections</h1>
        <div className="period-selector">
          {[30, 60, 90].map((d) => (
            <button
              key={d}
              className={`period-btn${daysAhead === d ? " active" : ""}`}
              onClick={() => setDaysAhead(d)}
            >
              {d}d
            </button>
          ))}
        </div>
      </div>

      {loading ? (
        <p className="loading-text">Loading...</p>
      ) : data.length === 0 ? (
        <p className="text-muted">
          Not enough balance history to generate a projection.
        </p>
      ) : (
        <div className="chart-container">
          <ResponsiveContainer width="100%" height={380}>
            <ComposedChart data={chartData}>
              <defs>
                <linearGradient
                  id="actualGrad"
                  x1="0"
                  y1="0"
                  x2="0"
                  y2="1"
                >
                  <stop
                    offset="5%"
                    stopColor="var(--success)"
                    stopOpacity={0.25}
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
                formatter={(v, name) =>
                  v != null && typeof v === "number"
                    ? [
                        fmt(v),
                        name === "actual" ? "Actual" : "Projected",
                      ]
                    : ["--", String(name)]
                }
              />
              {todayLabel && (
                <ReferenceLine
                  x={todayLabel}
                  stroke="var(--text-dimmed)"
                  strokeDasharray="4 4"
                  label={{
                    value: "Today",
                    position: "top",
                    fill: "var(--text-muted)",
                    fontSize: 12,
                  }}
                />
              )}
              <Area
                type="monotone"
                dataKey="actual"
                stroke="var(--success)"
                fill="url(#actualGrad)"
                strokeWidth={2}
                connectNulls={false}
              />
              <Line
                type="monotone"
                dataKey="projected"
                stroke="var(--accent)"
                strokeDasharray="6 3"
                strokeWidth={2}
                dot={false}
                connectNulls={false}
              />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      )}
    </div>
  );
}
