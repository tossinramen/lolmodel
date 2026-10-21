import { useState } from "react";
import { fmt1 } from "../lib/format";
import { useDraggable } from "../lib/useDraggable";

const FILTERS = [["all", "All"], ["home", "Home"], ["away", "Away"], ["win", "Win"], ["loss", "Loss"]];
/** A box-score cell: made-attempted, a decimal, or a plain count. */
const boxCell = (c, g, I) =>
  c.ma ? `${g[I[c.ma[0]]]}-${g[I[c.ma[1]]]}` : c.dec ? fmt1(g[I[c.f]]) : g[I[c.f]];

/** Every game this player has logged against tonight's opponent, full box score. */
export function H2HPanel({ D, row, onClose }) {
  const drag = useDraggable();
  const [f, setF] = useState("all");
  const P = D.players[row.pid] || {};
  const I = D.I, line = row.c.L;
  const logs = D.logs[row.pid] || [], v = D.values(row.pid, row.cat);
  const box = D.sp.boxCols(P);

  const games = logs
    .map((g, i) => ({ g, val: v[i] }))
    .filter(x => x.g[1] === row.opp)
    .filter(({ g }) => f === "all" || (f === "home" && g[2]) || (f === "away" && !g[2]) ||
      (f === "win" && g[5] === "W") || (f === "loss" && g[5] === "L"));
  const over = games.filter(x => x.val > line).length;
  const under = games.filter(x => x.val < line).length;

  return (
    <aside className="parlay modal h2h" ref={drag.ref} style={drag.style}
      role="dialog" aria-label="Head to head">
      <header onMouseDown={drag.onMouseDown}>
        <b>HEAD TO HEAD</b>
        <span className="dim">{P.n} vs {row.opp} · {D.cats[row.cat]} line {line}</span>
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
      </header>
      <div className="mt-body">
        <div className="mt-hist-head">
          <span className="mt-filters">
            {FILTERS.map(([k, label]) => (
              <button key={k} type="button" className={f === k ? "on" : ""} onClick={() => setF(k)}>{label}</button>
            ))}
          </span>
          <span className="tally">
            <span className="pos">{over} over</span> · <span className="neg">{under} under</span>
            <span className="dim"> of {games.length}</span>
          </span>
        </div>
        <div className="panelbox">
          <table className="mt-games h2h-tbl">
            <thead>
              <tr>
                <th>Date</th><th>H/A</th><th>W/L</th>
                {box.map(c => <th key={c.l}>{c.l}</th>)}
                <th>{D.cats[row.cat]}</th><th>O/U</th>
              </tr>
            </thead>
            <tbody>
              {games.map(({ g, val }, i) => (
                <tr key={`${g[0]}-${i}`}>
                  <td className="l">{g[0]}</td>
                  <td className="dim">{g[2] ? "H" : "A"}</td>
                  <td className={g[5] === "W" ? "pos" : "neg"}>{g[5] || "—"}</td>
                  {box.map(c => <td key={c.l}>{boxCell(c, g, I)}</td>)}
                  <td><b>{val}</b></td>
                  <td className={`tone ${val > line ? "g" : "r"}`}>{val > line ? "O" : "U"}</td>
                </tr>
              ))}
              {games.length === 0 && (
                <tr><td colSpan={box.length + 5} className="dim">No games against {row.opp} match that filter.</td></tr>
              )}
            </tbody>
          </table>
        </div>
      </div>
    </aside>
  );
}
