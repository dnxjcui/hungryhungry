import React from "react";
import { apiPost } from "../../api/client";
import type { CategoryNode } from "../../types";
import "./CategoryTree.css";

const NODE_W = 120;
const NODE_H = 32;
const H_GAP = 24;
const V_GAP = 56;

interface Positioned {
  node: CategoryNode;
  x: number;
  y: number;
  children: Positioned[];
}

function leafCount(n: CategoryNode): number {
  if (n.children.length === 0) return 1;
  return n.children.reduce((s, c) => s + leafCount(c), 0);
}

function layout(node: CategoryNode, x: number, y: number): Positioned {
  if (node.children.length === 0) {
    return { node, x, y, children: [] };
  }

  const childPositions: Positioned[] = [];
  let cursor = x;
  for (const child of node.children) {
    const w = leafCount(child) * (NODE_W + H_GAP) - H_GAP;
    const childX = cursor + w / 2;
    childPositions.push(layout(child, childX, y + V_GAP + NODE_H));
    cursor += w + H_GAP;
  }

  const totalWidth = cursor - H_GAP - x;
  const parentX = x + totalWidth / 2;

  return { node, x: parentX, y, children: childPositions };
}

function layoutForest(roots: CategoryNode[]): {
  positions: Positioned[];
  width: number;
  height: number;
} {
  const positions: Positioned[] = [];
  let cursor = 0;

  for (const root of roots) {
    const w = leafCount(root) * (NODE_W + H_GAP) - H_GAP;
    const rootX = cursor + w / 2;
    positions.push(layout(root, rootX, 0));
    cursor += w + H_GAP;
  }

  function maxDepth(p: Positioned): number {
    if (p.children.length === 0) return p.y;
    return Math.max(...p.children.map(maxDepth));
  }

  const totalWidth = cursor - H_GAP;
  const totalHeight =
    positions.length > 0
      ? Math.max(...positions.map(maxDepth)) + NODE_H + 16
      : NODE_H;

  return { positions, width: totalWidth, height: totalHeight };
}

interface Props {
  tree: CategoryNode[];
  onRefresh: () => void;
}

export default function CategoryTree({ tree, onRefresh }: Props) {
  const { positions, width, height } = layoutForest(tree);

  const handleClick = async (node: CategoryNode) => {
    if (node.name === "Other") return;
    const endpoint = node.is_active
      ? `/categories/${node.id}/deactivate`
      : `/categories/${node.id}/reactivate`;
    await apiPost(endpoint);
    onRefresh();
  };

  function renderLines(pos: Positioned): React.ReactElement[] {
    const lines: React.ReactElement[] = [];
    for (const child of pos.children) {
      const x1 = pos.x + NODE_W / 2;
      const y1 = pos.y + NODE_H;
      const x2 = child.x + NODE_W / 2;
      const y2 = child.y;
      const midY = y1 + (y2 - y1) / 2;
      lines.push(
        <path
          key={`${pos.node.id}-${child.node.id}`}
          d={`M${x1},${y1} L${x1},${midY} L${x2},${midY} L${x2},${y2}`}
          className="tree-line"
        />
      );
      lines.push(...renderLines(child));
    }
    return lines;
  }

  function renderNodes(pos: Positioned): React.ReactElement[] {
    const nodes: React.ReactElement[] = [];
    const isOther = pos.node.name === "Other";
    const cls = [
      "tree-node",
      pos.node.is_active ? "active" : "inactive",
      isOther ? "root" : "",
    ]
      .filter(Boolean)
      .join(" ");

    nodes.push(
      <g
        key={pos.node.id}
        onClick={() => handleClick(pos.node)}
        className={cls}
        style={{ cursor: isOther ? "default" : "pointer" }}
      >
        <rect
          x={pos.x}
          y={pos.y}
          width={NODE_W}
          height={NODE_H}
          rx={6}
        />
        <text
          x={pos.x + NODE_W / 2}
          y={pos.y + NODE_H / 2}
          dominantBaseline="central"
          textAnchor="middle"
        >
          {pos.node.name}
        </text>
      </g>
    );
    for (const child of pos.children) {
      nodes.push(...renderNodes(child));
    }
    return nodes;
  }

  const svgW = Math.max(width + NODE_W, 300);
  const svgH = height + 16;
  const padX = NODE_W / 2 + 8;

  return (
    <div className="category-tree-wrapper">
      <svg
        width={svgW + padX * 2}
        height={svgH + 16}
        viewBox={`${-padX} -8 ${svgW + padX * 2} ${svgH + 16}`}
      >
        {positions.flatMap(renderLines)}
        {positions.flatMap(renderNodes)}
      </svg>
    </div>
  );
}
