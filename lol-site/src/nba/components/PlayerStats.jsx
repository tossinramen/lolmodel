import { isHit } from "../lib/board";
import { fmt1 } from "../lib/format";

/** One season-table cell: games played, a per-game mean, or a percentage
 *  from season totals (a mean of per-game percentages is not the percentage). */
function seasonCell(col, g, I) {
  const tot = f => g.reduce((a, x) => a + (x[I[f]] || 0), 0);
  if (col.gp) return g.length;
  if (col.pct) {
    const att = tot(col.pct[1]);
    return att ? fmt1((100 * tot(col.pct[0])) / att) : "—";
  }
  return fmt1(tot(col.avg) / g.length);
}

/** Per-season averages, straight off the logs in the board. Columns come from
 *  the sport profile, so football shows passing/rushing/receiving by position. */
export function SeasonTable({ D, pid }) {
  const logs = D.logs[pid] || [], I = D.I;
  const cols = D.sp.seasonCols(D.players[pid]);
  const rows = D.meta.seasons
    .map((label, idx) => ({ label, g: logs.filter(x => x[3] === idx) }))
    .filter(r => r.g.length).reverse();
  if (!rows.length) return null;
  return (
    <table className="seasons">
      <thead>
        <tr><th>Season</th>{cols.map(c => <th key={c.l}>{c.l}</th>)}</tr>
      </thead>
      <tbody>
        {rows.map(r => (
          <tr key={r.label}>
            <td className="l">{r.label}</td>
            {cols.map(c => <td key={c.l}>{seasonCell(c, r.g, I)}</td>)}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Last 20 games as bars against the line, oldest on the left. */
export function GameChart({ D, r, side }) {
  const logs = (D.logs[r.pid] || []).slice(0, 20).reverse();
  const v = D.values(r.pid, r.cat).slice(0, 20).reverse();
  if (!v.length) return <div className="dim">No {D.sp.league} games logged yet.</div>;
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
              <title>{`${g[0]} ${g[2] ? "vs" : "@"} ${g[1]}: ${x} (${g[D.I[D.sp.usage.field]]} ${D.sp.usage.label})`}</title>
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
