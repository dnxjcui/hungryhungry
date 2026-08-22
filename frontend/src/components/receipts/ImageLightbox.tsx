import { useEffect, useRef, useState } from "react";
import "./ImageLightbox.css";

interface Props {
  src: string;
  alt: string;
  onClose: () => void;
  pageCount?: number;
  initialPage?: number;
}

export default function ImageLightbox({ src, alt, onClose, pageCount = 1, initialPage = 0 }: Props) {
  const [scale, setScale] = useState(1);
  const [dragging, setDragging] = useState(false);
  const [pos, setPos] = useState({ x: 0, y: 0 });
  const [page, setPage] = useState(initialPage);
  const dragStart = useRef({ x: 0, y: 0, posX: 0, posY: 0 });
  const containerRef = useRef<HTMLDivElement>(null);

  const multiPage = pageCount > 1;
  const imgSrc = multiPage ? `${src}?page=${page}` : src;

  const resetView = () => {
    setScale(1);
    setPos({ x: 0, y: 0 });
  };

  const goPage = (p: number) => {
    setPage(p);
    resetView();
  };

  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "+" || e.key === "=") setScale((s) => Math.min(s + 0.25, 5));
      if (e.key === "-") setScale((s) => Math.max(s - 0.25, 0.25));
      if (e.key === "0") resetView();
      if (multiPage && e.key === "ArrowLeft" && page > 0) goPage(page - 1);
      if (multiPage && e.key === "ArrowRight" && page < pageCount - 1) goPage(page + 1);
    };
    window.addEventListener("keydown", handleKey);
    return () => window.removeEventListener("keydown", handleKey);
  }, [onClose, page, pageCount, multiPage]);

  const handleWheel = (e: React.WheelEvent) => {
    e.preventDefault();
    const delta = e.deltaY > 0 ? -0.15 : 0.15;
    setScale((s) => Math.min(Math.max(s + delta, 0.25), 5));
  };

  const handleMouseDown = (e: React.MouseEvent) => {
    if (e.button !== 0) return;
    setDragging(true);
    dragStart.current = { x: e.clientX, y: e.clientY, posX: pos.x, posY: pos.y };
  };

  const handleMouseMove = (e: React.MouseEvent) => {
    if (!dragging) return;
    setPos({
      x: dragStart.current.posX + (e.clientX - dragStart.current.x),
      y: dragStart.current.posY + (e.clientY - dragStart.current.y),
    });
  };

  const handleMouseUp = () => setDragging(false);

  return (
    <div className="lb-overlay" onClick={onClose}>
      <div className="lb-controls" onClick={(e) => e.stopPropagation()}>
        {multiPage && (
          <>
            <button disabled={page === 0} onClick={() => goPage(page - 1)}>
              &larr;
            </button>
            <span className="lb-zoom-label">
              Page {page + 1}/{pageCount}
            </span>
            <button disabled={page >= pageCount - 1} onClick={() => goPage(page + 1)}>
              &rarr;
            </button>
            <span style={{ width: "1rem" }} />
          </>
        )}
        <button onClick={() => setScale((s) => Math.min(s + 0.25, 5))}>+</button>
        <span className="lb-zoom-label">{Math.round(scale * 100)}%</span>
        <button onClick={() => setScale((s) => Math.max(s - 0.25, 0.25))}>&minus;</button>
        <button onClick={resetView}>Reset</button>
        <button className="lb-close" onClick={onClose}>&times;</button>
      </div>
      <div
        ref={containerRef}
        className="lb-container"
        onClick={(e) => e.stopPropagation()}
        onWheel={handleWheel}
        onMouseDown={handleMouseDown}
        onMouseMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onMouseLeave={handleMouseUp}
        style={{ cursor: dragging ? "grabbing" : "grab" }}
      >
        <img
          src={imgSrc}
          alt={alt}
          draggable={false}
          style={{
            transform: `translate(${pos.x}px, ${pos.y}px) scale(${scale})`,
            transformOrigin: "center center",
          }}
        />
      </div>
    </div>
  );
}
