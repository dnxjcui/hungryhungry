import { Sankey, Tooltip, Rectangle } from "recharts";
import type { SankeyData } from "../../types";

const COLORS = [
  "#2a78d6", "#3fb950", "#d29922", "#f85149", "#a371f7",
  "#79c0ff", "#7ee787", "#e3b341", "#ff7b72", "#d2a8ff",
  "#56d364", "#ffa657", "#ff9bce", "#76e3ea", "#9098a8",
];

function fmt(n: number): string {
  return n.toLocaleString("en-US", { style: "currency", currency: "USD" });
}

interface Props {
  data: SankeyData;
  width: number;
}

function SankeyNode(props: any) {
  const { x, y, width, height, index, payload } = props;
  const fill = index === 0 ? "var(--accent)" : COLORS[(index - 1) % COLORS.length];
  return (
    <g>
      <Rectangle x={x} y={y} width={width} height={height} fill={fill} opacity={0.9} />
      {height > 14 && (
        <text
          x={x + width + 6}
          y={y + height / 2}
          dy={4}
          textAnchor="start"
          fill="var(--text-primary)"
          fontSize={11}
        >
          {payload.name}
        </text>
      )}
    </g>
  );
}

function SankeyLink(props: any) {
  const { sourceX, targetX, sourceY, targetY, sourceControlX, targetControlX, linkWidth } = props;
  return (
    <path
      d={`
        M${sourceX},${sourceY + linkWidth / 2}
        C${sourceControlX},${sourceY + linkWidth / 2}
         ${targetControlX},${targetY + linkWidth / 2}
         ${targetX},${targetY + linkWidth / 2}
        L${targetX},${targetY - linkWidth / 2}
        C${targetControlX},${targetY - linkWidth / 2}
         ${sourceControlX},${sourceY - linkWidth / 2}
         ${sourceX},${sourceY - linkWidth / 2}
        Z
      `}
      fill="var(--accent)"
      opacity={0.15}
      stroke="var(--accent)"
      strokeWidth={0.5}
      strokeOpacity={0.3}
    />
  );
}

export default function CategorySankey({ data, width }: Props) {
  if (!data.nodes.length || !data.links.length) {
    return <p className="text-muted">No spending flow data for this period.</p>;
  }

  const h = Math.max(280, data.nodes.length * 28);

  return (
    <Sankey
      width={width}
      height={h}
      data={data}
      nodeWidth={12}
      nodePadding={14}
      linkCurvature={0.5}
      iterations={64}
      node={<SankeyNode />}
      link={<SankeyLink />}
      margin={{ top: 8, right: 120, bottom: 8, left: 8 }}
    >
      <Tooltip
        contentStyle={{
          background: "var(--bg-card)",
          border: "1px solid var(--border)",
          borderRadius: "var(--radius-sm)",
          color: "var(--text-primary)",
          fontSize: "0.8rem",
        }}
        formatter={(value: number) => fmt(value)}
      />
    </Sankey>
  );
}
