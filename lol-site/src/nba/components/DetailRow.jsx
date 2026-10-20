import { useEffect, useState } from "react";
import { isHit } from "../lib/board";
import { fmt1 } from "../lib/format";

/** Per-season box-score averages, straight off the logs in board.json. */
function seasonLines(D, pid) {
  const logs = D.logs[pid] || [], I = D.I;
  return D.meta.seasons.map((label, idx) => {
    const g = logs.filter(x => x[3] === idx);
    if (!g.length) return null;
    const avg = f => g.reduce((a, x) => a + (x[I[f]] || 0), 0) / g.length;
    const tot = f => g.reduce((a, x) => a + (x[I[f]] || 0), 0);
    const pctOf = (made, att) => (tot(att) ? (100 * tot(made)) / tot(att) : null);
    return {
      label, gp: g.length, min: avg("min"), pts: avg("pts"), reb: avg("reb"),
      ast: avg("ast"), stl: avg("stl"), blk: avg("blk"), tov: avg("tov"),
      fg: pctOf("fgm", "fga"), tp: pctOf("fg3m", "fg3a"), ft: pctOf("ftm", "fta"),
    };
  }).filter(Boolean).reverse();
}

const COLS = [["GP", r => r.gp], ["MIN", r => fmt1(r.min)], ["PTS", r => fmt1(r.pts)],
  ["REB", r => fmt1(r.reb)], ["AST", r => fmt1(r.ast)], ["STL", r => fmt1(r.stl)],
  ["BLK", r => fmt1(r.blk)], ["TOV", r => fmt1(r.tov)],
  ["FG%", r => (r.fg == null ? "—" : fmt1(r.fg))],
  ["3P%", r => (r.tp == null ? "—" : fmt1(r.tp))],
  ["FT%", r => (r.ft == null ? "—" : fmt1(r.ft))]];

function SeasonTable({ D, pid }) {
  const rows = seasonLines(D, pid);
  if (!rows.length) return null;
  return (
    <table className="seasons">
      <thead>
        <tr><th>Season</th>{COLS.map(([h]) => <th key={h}>{h}</th>)}</tr>
      </thead>
      <tbody>
        {rows.map(r => (
          <tr key={r.label}>
            <td className="l">{r.label}</td>
            {COLS.map(([h, f]) => <td key={h}>{f(r)}</td>)}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Last 20 games as bars against the line, oldest on the left. */
function GameChart({ D, r, side }) {
  const logs = (D.logs[r.pid] || []).slice(0, 20).reverse();
  const v = D.values(r.pid, r.cat).slice(0, 20).reverse();
  if (!v.length) return <div className="dim">No NBA games logged yet.</div>;
  const L = r.c.L, hit = isHit(side, L);
  const W = Math.max(520, v.length * 38), H = 170, top = 18, bottom = 34, bw = 26;
  const max = Math.max(L * 1.25, ...v, 1);
  const y = x => top + (H - top - bottom) * (1 - x / max);
  const step = (W - 40) / v.length;
  return (
    <svg className="chart" width={W} height={H} viewBox={`0 0 ${W} ${H}`}>
      {v.map((x, i) => {
        const g = logs[i], cx = 20 + i * step, yy = y(x);
        return (
          <g key={i}>
            <rect className="bar" x={cx} y={yy} width={bw} height={Math.max(1, H - bottom - yy)} rx="3"
              fill={hit(x) ? "var(--good)" : "var(--bad)"}>
              <title>{`${g[0]} ${g[2] ? "vs" : "@"} ${g[1]}: ${x} (${g[D.I.min]} min)`}</title>
            </rect>
            <text className="val" x={cx + bw / 2} y={yy - 4} textAnchor="middle">{x}</text>
            <text x={cx + bw / 2} y={H - bottom + 13} textAnchor="middle">{g[1]}</text>
            <text x={cx + bw / 2} y={H - bottom + 25} textAnchor="middle">{`${+g[0].slice(5, 7)}/${+g[0].slice(8)}`}</text>
          </g>
        );
      })}
      <line className="lineMark" x1="10" x2={W - 10} y1={y(L)} y2={y(L)} />
      <text x={W - 12} y={y(L) - 4} textAnchor="end">{L}</text>
    </svg>
  );
}

export function DetailRow({ D, r, side, colSpan, hasCustom, onLine }) {
  const P = D.players[r.pid];
  const [draft, setDraft] = useState(String(r.c.L));
  useEffect(() => setDraft(String(r.c.L)), [r.c.L]);
  const commit = () => {
    const x = parseFloat(draft);
    if (Number.isNaN(x)) setDraft(String(r.c.L));
    else if (x !== r.c.L) onLine(x);
  };
  return (
    <tr className="detail">
      <td colSpan={colSpan}>
        <div className="detail-head">
          <span className="who">
            <b>{P.n}</b>
            <span className="chip">{P.t}</span>
            <span className="chip">{P.p}</span>
          </span>
          <label>
            Line{" "}
            <input type="number" step="0.5" value={draft} onChange={e => setDraft(e.target.value)}
              onBlur={commit} onKeyDown={e => e.key === "Enter" && commit()} />
          </label>
          {hasCustom && <button type="button" className="linkbtn" onClick={() => onLine(null)}>reset to {r.line}</button>}
        </div>
        <div className="panelbox">
          <GameChart D={D} r={r} side={side} />
        </div>
        <div className="panelbox">
          <SeasonTable D={D} pid={r.pid} />
        </div>
      </td>
    </tr>
  );
}
