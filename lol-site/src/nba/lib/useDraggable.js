import { useRef, useState } from "react";

export function useDraggable() {
  const ref = useRef(null);
  const [pos, setPos] = useState(null);

  const onMouseDown = e => {
    if (e.button !== 0 || e.target.closest("button, input, select, a, label")) return;
    const r = ref.current.getBoundingClientRect();
    const dx = e.clientX - r.left, dy = e.clientY - r.top;
    const move = ev => setPos({
      x: Math.min(Math.max(0, ev.clientX - dx), window.innerWidth - 120),
      y: Math.min(Math.max(0, ev.clientY - dy), window.innerHeight - 48),
    });
    const up = () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
    e.preventDefault();
  };

  const style = pos
    ? { left: pos.x, top: pos.y, right: "auto", bottom: "auto", transform: "none" }
    : undefined;
  return { ref, style, onMouseDown };
}
