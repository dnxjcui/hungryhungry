import { PieChart, Pie, Cell, Tooltip, Legend, ResponsiveContainer } from "recharts";
import type { CategoryBreakdown } from "../../types";

const COLORS = [
  "#2a78d6", "#3fb950", "#d29922", "#f85149", "#a371f7",
  "#79c0ff", "#7ee787", "#e3b341", "#ff7b72", "#d2a8ff",
  "#56d364", "#ffa657", "#ff9bce", "#76e3ea", "#9098a8",
];

function fmt(n: number): string {
  return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

interface Props {
  data: CategoryBreakdown[];
}

export default function CategoryPieChart({ data }: Props) {
  if (data.length === 0)
    return <p className="text-muted">No spend data for this period.</p>;

  return (
    <ResponsiveContainer width="100%" height={340}>
      <PieChart>
        <Pie
          data={data}
          dataKey="amount"
          nameKey="category"
          cx="50%"
          cy="45%"
          innerRadius={45}
          outerRadius={95}
          paddingAngle={2}
          stroke="none"
        >
          {data.map((_, i) => (
            <Cell key={i} fill={COLORS[i % COLORS.length]} />
          ))}
        </Pie>
        <Tooltip
          contentStyle={{
            background: "var(--bg-card)",
            border: "1px solid var(--border)",
            borderRadius: "var(--radius-sm)",
            color: "var(--text-primary)",
          }}
          formatter={(v: number, name: string) => [fmt(v), name]}
        />
        <Legend
          verticalAlign="bottom"
          iconSize={8}
          wrapperStyle={{ fontSize: "0.7rem", color: "var(--text-muted)" }}
        />
      </PieChart>
    </ResponsiveContainer>
  );
}
