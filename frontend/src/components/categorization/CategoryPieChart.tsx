import { useMemo } from "react";
import { PieChart, Pie, Cell, Tooltip, Legend, ResponsiveContainer } from "recharts";
import type { CategoryBreakdown } from "../../types";

const PALETTE = [
  "#2a78d6", "#3fb950", "#d29922", "#f85149", "#a371f7",
  "#79c0ff", "#7ee787", "#e3b341", "#ff7b72", "#d2a8ff",
  "#56d364", "#ffa657", "#ff9bce", "#76e3ea", "#9098a8",
];

function stableHash(str: string): number {
  let h = 0;
  for (let i = 0; i < str.length; i++) {
    h = ((h << 5) - h + str.charCodeAt(i)) | 0;
  }
  return Math.abs(h);
}

function buildColorMap(allNames: string[]): Record<string, string> {
  const map: Record<string, string> = {};
  for (const name of allNames) {
    map[name] = PALETTE[stableHash(name) % PALETTE.length];
  }
  return map;
}

function fmt(n: number): string {
  return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

function CustomTooltip({ active, payload }: any) {
  if (!active || !payload?.[0]) return null;
  const { category, amount } = payload[0].payload;
  return (
    <div style={{
      background: "transparent",
      border: "none",
      padding: 0,
      whiteSpace: "nowrap",
    }}>
      <span style={{
        color: "#fff",
        fontWeight: 600,
        fontSize: "0.85rem",
        textShadow: "-1px -1px 0 #000, 1px -1px 0 #000, -1px 1px 0 #000, 1px 1px 0 #000",
      }}>
        {category} : {fmt(amount)}
      </span>
    </div>
  );
}

interface Props {
  data: CategoryBreakdown[];
  allCategoryNames: string[];
}

export default function CategoryPieChart({ data, allCategoryNames }: Props) {
  const colorMap = useMemo(() => buildColorMap(allCategoryNames), [allCategoryNames]);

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
          {data.map((entry) => (
            <Cell
              key={entry.category}
              fill={colorMap[entry.category] || "#9098a8"}
            />
          ))}
        </Pie>
        <Tooltip content={<CustomTooltip />} />
        <Legend
          verticalAlign="bottom"
          iconSize={8}
          wrapperStyle={{ fontSize: "0.7rem", color: "var(--text-muted)" }}
          formatter={(value: string) => (
            <span style={{ color: colorMap[value] || "var(--text-muted)" }}>{value}</span>
          )}
        />
      </PieChart>
    </ResponsiveContainer>
  );
}
