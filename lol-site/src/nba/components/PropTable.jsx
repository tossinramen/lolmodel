import { Fragment, cloneElement, useRef } from "react";

// How far the pointer must travel before a press counts as a pan, not a click.
const PAN_SLOP = 6;

export function PropTable({ rows, columns, ctx, sort, onSort, openKey, onOpen, onScroll, emptyText }) {
  const wrap = useRef(null);

  // Click-and-drag pans the table sideways, so it can be scrolled with an
  // ordinary mouse in a narrow window (otherwise only shift+wheel or a trackpad
  // would do it). A press that turns into a pan swallows the click that follows,
  // so dragging across a row does not also open it.
  const onMouseDown = e => {
    if (e.button !== 0 || e.target.closest("button, input, select, a, .odds")) return;
    const el = wrap.current, x0 = e.clientX, left0 = el.scrollLeft;
    let panning = false;
    const move = ev => {
      const dx = ev.clientX - x0;
      if (!panning && Math.abs(dx) > PAN_SLOP) { panning = true; el.classList.add("panning"); }
      if (panning) el.scrollLeft = left0 - dx;
    };
    const up = () => {
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      el.classList.remove("panning");
      if (panning) {
        const swallow = ev => { ev.stopPropagation(); ev.preventDefault(); };
        el.addEventListener("click", swallow, { capture: true, once: true });
        setTimeout(() => el.removeEventListener("click", swallow, { capture: true }), 0);
      }
    };
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
  };

  return (
    <div className="wrap" ref={wrap} onScroll={onScroll} onMouseDown={onMouseDown}>
      <table>
        <thead>
          <tr>
            {columns.map(c => (
              <th key={c.k} data-col={c.k} title={c.title} className={c.nosort ? "nosort" : ""}
                onClick={() => !c.nosort && onSort(c.k)}>
                {c.l}
                {sort.k === c.k && <span className="arr">{sort.dir < 0 ? "↓" : "↑"}</span>}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.length === 0 && (
            <tr><td colSpan={columns.length} className="empty">{emptyText}</td></tr>
          )}
          {rows.map(r => (
            <tr key={r.key} className={`row${openKey === r.key ? " open" : ""}`} onClick={() => onOpen(r.key)}>
              {/* data-col lets CSS pin the key columns when panning sideways */}
              {columns.map(c => <Fragment key={c.k}>{cloneElement(c.td(r, ctx), { "data-col": c.k })}</Fragment>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
