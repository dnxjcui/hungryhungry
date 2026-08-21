import React, { useCallback, useEffect, useRef, useState } from "react";
import { apiPost } from "../../api/client";
import type { CategoryNode } from "../../types";
import "./CategoryTree.css";

const ROOT_NAMES = new Set([
  "All Spending (Other By Default)",
  "All Income",
]);
const NODE_H = 32;
const V_GAP = 48;
const H_PAD = 12;

interface Positioned {
  node: CategoryNode;
  x: number;
  y: number;
  w: number;
  children: Positioned[];
}

function leafCount(n: CategoryNode): number {
  if (n.children.length === 0) return 1;
  return n.children.reduce((s, c) => s + leafCount(c), 0);
}

function layout(
  node: CategoryNode,
  x: number,
  y: number,
  nodeW: number,
  hGap: number,
): Positioned {
  if (node.children.length === 0) {
    return { node, x, y, w: nodeW, children: [] };
  }

  const childPositions: Positioned[] = [];
  let cursor = x;
  for (const child of node.children) {
    const w = leafCount(child) * (nodeW + hGap) - hGap;
    const childX = cursor + w / 2 - nodeW / 2;
    childPositions.push(
      layout(child, childX, y + V_GAP + NODE_H, nodeW, hGap),
    );
    cursor += w + hGap;
  }

  const totalWidth = cursor - hGap - x;
  const parentX = x + totalWidth / 2 - nodeW / 2;

  return { node, x: parentX, y, w: nodeW, children: childPositions };
}

function layoutForest(
  roots: CategoryNode[],
  containerWidth: number,
): {
  positions: Positioned[];
  width: number;
  height: number;
} {
  const totalLeaves = roots.reduce((s, r) => s + leafCount(r), 0);

  const maxNodeW = 120;
  const minNodeW = 60;
  const minHGap = 8;

  let nodeW = maxNodeW;
  let hGap = 16;

  const needed = totalLeaves * (nodeW + hGap) - hGap;
  if (needed > containerWidth && containerWidth > 0) {
    nodeW = Math.max(
      minNodeW,
      (containerWidth + hGap) / totalLeaves - hGap,
    );
    const stillNeeded = totalLeaves * (nodeW + hGap) - hGap;
    if (stillNeeded > containerWidth) {
      hGap = Math.max(
        minHGap,
        (containerWidth - totalLeaves * nodeW) / Math.max(totalLeaves - 1, 1),
      );
    }
  }

  const positions: Positioned[] = [];
  let cursor = 0;

  for (const root of roots) {
    const w = leafCount(root) * (nodeW + hGap) - hGap;
    positions.push(layout(root, cursor, 0, nodeW, hGap));
    cursor += w + hGap;
  }

  function maxDepth(p: Positioned): number {
    if (p.children.length === 0) return p.y;
    return Math.max(...p.children.map(maxDepth));
  }

  const totalWidth = cursor - hGap;
  const totalHeight =
    positions.length > 0
      ? Math.max(...positions.map(maxDepth)) + NODE_H + 16
      : NODE_H;

  return { positions, width: totalWidth, height: totalHeight };
}

function collectDescendantIds(node: CategoryNode): Set<number> {
  const ids = new Set<number>();
  for (const child of node.children) {
    ids.add(child.id);
    for (const id of collectDescendantIds(child)) ids.add(id);
  }
  return ids;
}

function findNode(roots: CategoryNode[], id: number): CategoryNode | undefined {
  for (const r of roots) {
    if (r.id === id) return r;
    const found = findNode(r.children, id);
    if (found) return found;
  }
  return undefined;
}

interface Props {
  tree: CategoryNode[];
  onRefresh: () => void;
  onContextMenu?: (
    e: React.MouseEvent,
    node: CategoryNode,
  ) => void;
}

export default function CategoryTree({
  tree,
  onRefresh,
  onContextMenu,
}: Props) {
  const wrapperRef = useRef<HTMLDivElement>(null);
  const [containerWidth, setContainerWidth] = useState(800);
  const [dragId, setDragId] = useState<number | null>(null);
  const [dropTargetId, setDropTargetId] = useState<number | null>(null);
  const dragStartPos = useRef<{ x: number; y: number } | null>(null);
  const didDrag = useRef(false);

  useEffect(() => {
    const el = wrapperRef.current;
    if (!el) return;
    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        setContainerWidth(entry.contentRect.width);
      }
    });
    ro.observe(el);
    setContainerWidth(el.clientWidth);
    return () => ro.disconnect();
  }, []);

  const { positions, width, height } = layoutForest(tree, containerWidth);

  const handleClick = useCallback(
    async (node: CategoryNode) => {
      if (didDrag.current) return;
      if (ROOT_NAMES.has(node.name)) return;
      const endpoint = node.is_active
        ? `/categories/${node.id}/deactivate`
        : `/categories/${node.id}/reactivate`;
      await apiPost(endpoint);
      onRefresh();
    },
    [onRefresh],
  );

  const handleContextMenu = useCallback(
    (e: React.MouseEvent, node: CategoryNode) => {
      e.preventDefault();
      onContextMenu?.(e, node);
    },
    [onContextMenu],
  );

  const handleMouseDown = useCallback(
    (e: React.MouseEvent, node: CategoryNode) => {
      if (e.button !== 0) return;
      if (ROOT_NAMES.has(node.name)) return;
      dragStartPos.current = { x: e.clientX, y: e.clientY };
      didDrag.current = false;

      const onMove = (me: MouseEvent) => {
        if (!dragStartPos.current) return;
        const dx = me.clientX - dragStartPos.current.x;
        const dy = me.clientY - dragStartPos.current.y;
        if (Math.abs(dx) > 5 || Math.abs(dy) > 5) {
          if (!didDrag.current) {
            didDrag.current = true;
            setDragId(node.id);
          }
        }
      };

      const onUp = () => {
        document.removeEventListener("mousemove", onMove);
        document.removeEventListener("mouseup", onUp);
        dragStartPos.current = null;
        setDragId(null);
        setDropTargetId(null);
      };

      document.addEventListener("mousemove", onMove);
      document.addEventListener("mouseup", onUp);
    },
    [],
  );

  const handleMouseEnter = useCallback(
    (nodeId: number) => {
      if (dragId === null || dragId === nodeId) return;
      const dragNode = findNode(tree, dragId);
      if (dragNode) {
        const descendants = collectDescendantIds(dragNode);
        if (descendants.has(nodeId)) return;
      }
      setDropTargetId(nodeId);
    },
    [dragId, tree],
  );

  const handleMouseLeave = useCallback(
    (nodeId: number) => {
      if (dropTargetId === nodeId) setDropTargetId(null);
    },
    [dropTargetId],
  );

  const handleMouseUp = useCallback(
    async (nodeId: number) => {
      if (dragId === null || !didDrag.current) return;
      if (nodeId !== dragId && dropTargetId === nodeId) {
        try {
          await apiPost(`/categories/${dragId}/reparent`, {
            new_parent_id: nodeId,
          });
          onRefresh();
        } catch {
          // backend validates and returns an error — silently ignore here
        }
      }
    },
    [dragId, dropTargetId, onRefresh],
  );

  function renderLines(pos: Positioned): React.ReactElement[] {
    const lines: React.ReactElement[] = [];
    for (const child of pos.children) {
      const x1 = pos.x + pos.w / 2;
      const y1 = pos.y + NODE_H;
      const x2 = child.x + child.w / 2;
      const y2 = child.y;
      const midY = y1 + (y2 - y1) / 2;
      lines.push(
        <path
          key={`${pos.node.id}-${child.node.id}`}
          d={`M${x1},${y1} L${x1},${midY} L${x2},${midY} L${x2},${y2}`}
          className="tree-line"
        />,
      );
      lines.push(...renderLines(child));
    }
    return lines;
  }

  function renderNodes(pos: Positioned): React.ReactElement[] {
    const nodes: React.ReactElement[] = [];
    const isRoot = ROOT_NAMES.has(pos.node.name);
    const isDragSource = dragId === pos.node.id;
    const isDropTarget = dropTargetId === pos.node.id;
    const cls = [
      "tree-node",
      pos.node.is_active ? "active" : "inactive",
      isRoot ? "root" : "",
      isDragSource ? "dragging" : "",
      isDropTarget ? "drop-target" : "",
    ]
      .filter(Boolean)
      .join(" ");

    const fontSize = Math.max(9, Math.min(11, pos.w * 0.09));

    let cursor = "pointer";
    if (isRoot) cursor = "default";
    else if (dragId !== null) cursor = "grabbing";

    nodes.push(
      <g
        key={pos.node.id}
        onClick={() => handleClick(pos.node)}
        onContextMenu={(e) => handleContextMenu(e, pos.node)}
        onMouseDown={(e) => handleMouseDown(e, pos.node)}
        onMouseEnter={() => handleMouseEnter(pos.node.id)}
        onMouseLeave={() => handleMouseLeave(pos.node.id)}
        onMouseUp={() => handleMouseUp(pos.node.id)}
        className={cls}
        style={{ cursor }}
      >
        <rect x={pos.x} y={pos.y} width={pos.w} height={NODE_H} rx={6} />
        <text
          x={pos.x + pos.w / 2}
          y={pos.y + NODE_H / 2}
          dominantBaseline="central"
          textAnchor="middle"
          style={{ fontSize: `${fontSize}px` }}
        >
          {pos.node.name === "All Spending (Other By Default)"
            ? "All Spending"
            : pos.node.name}
        </text>
      </g>,
    );
    for (const child of pos.children) {
      nodes.push(...renderNodes(child));
    }
    return nodes;
  }

  const svgW = Math.max(width, 100);
  const svgH = height + 16;

  return (
    <div className="category-tree-wrapper" ref={wrapperRef}>
      <svg
        width="100%"
        viewBox={`-${H_PAD} -8 ${svgW + H_PAD * 2} ${svgH + 8}`}
        preserveAspectRatio="xMidYMin meet"
        style={{ maxHeight: `${svgH + 8}px` }}
      >
        {positions.flatMap(renderLines)}
        {positions.flatMap(renderNodes)}
      </svg>
    </div>
  );
}
