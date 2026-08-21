import { useCallback, useEffect, useRef, useState } from "react";
import { apiGet } from "../../api/client";
import type { CategoryBreakdown, CategoryNode, SankeyData } from "../../types";
import CategoryPieChart from "./CategoryPieChart";
import CategorySankey from "./CategorySankey";
import CategoryTree from "./CategoryTree";
import TreeContextMenu from "./TreeContextMenu";
import CategorySuggestions from "./CategorySuggestions";
import TransactionBrowser from "./TransactionBrowser";
import "./CategorizationPage.css";

interface CtxState {
  x: number;
  y: number;
  node: CategoryNode;
}

type TimeFrame = "7d" | "30d" | "1y";
const TIME_LABELS: Record<TimeFrame, string> = {
  "7d": "7 Days",
  "30d": "30 Days",
  "1y": "1 Year",
};

function dateRange(tf: TimeFrame): [string, string] {
  const end = new Date();
  const start = new Date();
  if (tf === "7d") start.setDate(end.getDate() - 7);
  else if (tf === "30d") start.setDate(end.getDate() - 30);
  else start.setFullYear(end.getFullYear() - 1);
  return [start.toISOString().slice(0, 10), end.toISOString().slice(0, 10)];
}

export default function CategorizationPage() {
  const [tree, setTree] = useState<CategoryNode[]>([]);
  const [breakdown, setBreakdown] = useState<CategoryBreakdown[]>([]);
  const [sankeyData, setSankeyData] = useState<SankeyData>({ nodes: [], links: [] });
  const [catNames, setCatNames] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [ctx, setCtx] = useState<CtxState | null>(null);
  const [timeFrame, setTimeFrame] = useState<TimeFrame>("30d");
  const sankeyRef = useRef<HTMLDivElement>(null);
  const [sankeyWidth, setSankeyWidth] = useState(500);

  useEffect(() => {
    const el = sankeyRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        setSankeyWidth(Math.floor(entry.contentRect.width) - 32);
      }
    });
    ro.observe(el);
    setSankeyWidth(el.clientWidth - 32);
    return () => ro.disconnect();
  }, []);

  const loadData = useCallback(() => {
    const [s, e] = dateRange(timeFrame);

    Promise.all([
      apiGet<CategoryNode[]>("/categories/tree?include_inactive=true"),
      apiGet<CategoryBreakdown[]>(
        `/analytics/category-breakdown?start=${s}&end=${e}`,
      ),
      apiGet<SankeyData>(`/analytics/category-flow?start=${s}&end=${e}`),
      apiGet<string[]>("/categories/names"),
    ]).then(([t, bd, flow, names]) => {
      setTree(t);
      setBreakdown(bd);
      setSankeyData(flow);
      setCatNames(names);
      setLoading(false);
    });
  }, [timeFrame]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleContextMenu = useCallback(
    (e: React.MouseEvent, node: CategoryNode) => {
      setCtx({ x: e.clientX, y: e.clientY, node });
    },
    [],
  );

  if (loading) return <p className="loading-text">Loading...</p>;

  return (
    <div className="categorization-page">
      <div className="cat-section-header">
        <h1>Categorization</h1>
        <div className="time-frame-btns">
          {(Object.keys(TIME_LABELS) as TimeFrame[]).map((tf) => (
            <button
              key={tf}
              className={`tf-btn${timeFrame === tf ? " active" : ""}`}
              onClick={() => setTimeFrame(tf)}
            >
              {TIME_LABELS[tf]}
            </button>
          ))}
        </div>
      </div>

      <div className="cat-top-row">
        <section className="cat-section cat-pie-section">
          <h2>Spending Breakdown</h2>
          <CategoryPieChart data={breakdown} allCategoryNames={catNames} />
        </section>

        <section className="cat-section cat-sankey-section" ref={sankeyRef}>
          <h2>Category Flow</h2>
          <CategorySankey data={sankeyData} width={sankeyWidth} />
        </section>
      </div>

      <section className="cat-section">
        <h2>Category Tree</h2>
        <p className="tree-hint">
          Click to toggle active/inactive. Right-click to add, rename, or
          delete. Drag a node onto another to reparent it.
        </p>
        <CategoryTree
          tree={tree}
          onRefresh={loadData}
          onContextMenu={handleContextMenu}
        />
      </section>

      <CategorySuggestions onRefresh={loadData} />

      <TransactionBrowser categories={catNames} onRefresh={loadData} />

      {ctx && (
        <TreeContextMenu
          x={ctx.x}
          y={ctx.y}
          node={ctx.node}
          onClose={() => setCtx(null)}
          onRefresh={loadData}
        />
      )}
    </div>
  );
}
