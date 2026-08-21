import { useEffect, useRef, useState } from "react";
import { apiDelete, apiPost } from "../../api/client";
import type { CategoryNode } from "../../types";
import "./TreeContextMenu.css";

interface Props {
  x: number;
  y: number;
  node: CategoryNode;
  onClose: () => void;
  onRefresh: () => void;
}

export default function TreeContextMenu({
  x,
  y,
  node,
  onClose,
  onRefresh,
}: Props) {
  const ref = useRef<HTMLDivElement>(null);
  const [mode, setMode] = useState<"menu" | "add" | "rename">("menu");
  const [inputValue, setInputValue] = useState("");
  const [error, setError] = useState("");
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    if (mode !== "menu" && inputRef.current) {
      inputRef.current.focus();
    }
  }, [mode]);

  useEffect(() => {
    const handler = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) {
        onClose();
      }
    };
    document.addEventListener("mousedown", handler);
    return () => document.removeEventListener("mousedown", handler);
  }, [onClose]);

  const handleAdd = async () => {
    const name = inputValue.trim();
    if (!name) return;
    setError("");
    try {
      await apiPost("/categories", {
        name,
        parent_name: node.name,
      });
      onRefresh();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed");
    }
  };

  const handleRename = async () => {
    const name = inputValue.trim();
    if (!name) return;
    setError("");
    try {
      await apiPost(`/categories/${node.id}/rename`, { name });
      onRefresh();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed");
    }
  };

  const handleDelete = async () => {
    try {
      await apiDelete(`/categories/${node.id}`);
      onRefresh();
      onClose();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Failed");
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Enter") {
      if (mode === "add") handleAdd();
      else if (mode === "rename") handleRename();
    } else if (e.key === "Escape") {
      onClose();
    }
  };

  const isRoot =
    node.name === "All Spending (Other By Default)" ||
    node.name === "All Income";

  if (mode === "add") {
    return (
      <div className="tree-ctx-menu" style={{ left: x, top: y }} ref={ref}>
        <div className="ctx-input-row">
          <input
            ref={inputRef}
            className="ctx-input"
            placeholder={`Child of ${node.name}`}
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            onKeyDown={handleKeyDown}
          />
          <button className="ctx-ok" onClick={handleAdd}>
            Add
          </button>
        </div>
        {error && <div className="ctx-error">{error}</div>}
      </div>
    );
  }

  if (mode === "rename") {
    return (
      <div className="tree-ctx-menu" style={{ left: x, top: y }} ref={ref}>
        <div className="ctx-input-row">
          <input
            ref={inputRef}
            className="ctx-input"
            placeholder="New name"
            value={inputValue}
            onChange={(e) => setInputValue(e.target.value)}
            onKeyDown={handleKeyDown}
          />
          <button className="ctx-ok" onClick={handleRename}>
            Save
          </button>
        </div>
        {error && <div className="ctx-error">{error}</div>}
      </div>
    );
  }

  return (
    <div className="tree-ctx-menu" style={{ left: x, top: y }} ref={ref}>
      <button
        className="ctx-item"
        onClick={() => {
          setInputValue("");
          setMode("add");
        }}
      >
        Add child category
      </button>
      {!isRoot && (
        <button
          className="ctx-item"
          onClick={() => {
            setInputValue(node.name);
            setMode("rename");
          }}
        >
          Rename
        </button>
      )}
      {!isRoot && (
        <button className="ctx-item ctx-danger" onClick={handleDelete}>
          Delete
        </button>
      )}
      {error && <div className="ctx-error">{error}</div>}
    </div>
  );
}
