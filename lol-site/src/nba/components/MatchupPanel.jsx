// Building blocks for the player popup's matchup section.
import { useMemo, useState } from "react";
import { fmt1 } from "../lib/format";

// Positions, defence-table rows, pace and usage labels all come from the sport
// profile (lib/sport.js), so the same pieces serve the NBA and NFL boards.

/** Rank 1 allows the least (or plays slowest). A high rank therefore helps an
 *  over and hurts an under; bands follow the board's red/yellow/green. */
export const favBand = (rank, side) => {
  if (!rank) return "y";
  const r = side === "over" ? rank : 31 - rank;
  return r >= 21 ? "g" : r >= 11 ? "y" : "r";
};

export function DefenceTable({ D, team, slot, side }) {
  const rec = D.defense5 && D.defense5[team] && D.defense5[team][slot];
  const lg = (D.league5 && D.league5[slot]) || {};
  const pace = D.pace && D.pace[team];
  if (!rec && !pace) return <p className="dim">No defensive splits for {team} yet.</p>;
  return (
    <table className="mt-def">
      <thead>
        <tr><th>{team} allows to {slot}</th><th>Per game</th><th>Rank</th><th>Lg avg</th></tr>
      </thead>
      <tbody>
        {pace && (
          <tr>
            <td className="l">PACE <span className="dim">{D.sp.paceLabel}</span></td>
            <td className={`tone ${favBand(pace[0], side)}`}>{fmt1(pace[1])}</td>
            <td className={`tone ${favBand(pace[0], side)}`}>{pace[0]}</td>
            <td className="dim">{D.league_pace == null ? "—" : fmt1(D.league_pace)}</td>
          </tr>
        )}
        {rec && D.sp.defCats
          // Football: only the markets that fit the slot - nothing passing for a TE.
          .filter(([k]) => rec[k] && (!D.sp.posCats || (D.sp.posCats[slot] || []).includes(k)))
          .map(([k, label]) => {
          const rank = rec[k][0], val = rec[k][1], band = favBand(rank, side);
          return (
            <tr key={k}>
              <td className="l">{label}</td>
              <td className={`tone ${band}`}>{val == null ? "—" : fmt1(val)}</td>
              <td className={`tone ${band}`}>{rank || "—"}</td>
              <td className="dim">{lg[k] == null ? "—" : fmt1(lg[k])}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

export function Lineup({ D, team, side }) {
  const all = (side && side.players) || [];
  const starters = all.filter(p => D.sp.positions.includes(p.pos));
  const confirmed = side && side.status === "confirmed";
  return (
    <div className="mt-lineup">
      <div className="mt-lineup-head">
        <b>{team}</b>
        <span className={`chip ${confirmed ? "ok" : "warn"}`}>
          {confirmed ? "CONFIRMED" : "EXPECTED"}
        </span>
      </div>
      <ul className="mt-five">
        {starters.map(p => (
          <li key={p.name} className={p.inj ? "out" : ""}>
            <span className="slot">{p.pos}</span>{p.name}
            {p.inj && <span className="tag inj">{p.inj}</span>}
          </li>
        ))}
        {starters.length === 0 && <li className="dim">No lineup posted.</li>}
      </ul>
    </div>
  );
}

export function Depth({ D, team, slot, outNames }) {
  const rows = (D.depth && D.depth[team]) || [];
  if (!rows.length) return null;
  return (
    <div className="mt-depth">
      <div className="grp">{team} rotation by minutes</div>
      <ul>
        {rows.map(p => (
          <li key={p.pid} className={`${p.slot === slot ? "on" : ""} ${outNames.has(p.n) ? "out" : ""}`}>
            <span className="slot">{p.slot || "—"}</span>
            <span className="nm">{p.n}</span>
            <span className="dim">{p.mpg}{D.sp.usage.depth === "mpg" ? " mpg" : "% snaps"} · {p.gp} gp</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

const FILTERS = [["all", "All"], ["home", "Home"], ["away", "Away"],
  ["win", "Win"], ["loss", "Loss"], ["over", "Over"], ["under", "Under"]];

const passes = (r, f, line) =>
  f === "all" ||
  (f === "home" && r.home) || (f === "away" && !r.home) ||
  (f === "win" && r.wl === "W") || (f === "loss" && r.wl === "L") ||
  (f === "over" && r.val > line) || (f === "under" && r.val < line);

/** Last 10 games. `restrict` narrows to games with / without a teammate. */
export function History({ D, pid, cat, line, title, restrict }) {
  const [f, setF] = useState("all");
  const rows = useMemo(() => {
    const logs = D.logs[pid] || [], v = D.values(pid, cat);
    return logs.map((g, i) => ({
      key: `${g[0]}|${g[1]}`, date: g[0], opp: g[1], home: !!g[2], wl: g[5],
      min: g[D.I[D.sp.usage.field]], val: v[i],
    }));
  }, [D, pid, cat]);

  const inScope = restrict
    ? rows.filter(r => restrict.mode === "with"
      ? restrict.keys.has(r.key)
      : !restrict.keys.has(r.key) && r.date >= restrict.lo)
    : rows;
  const shown = inScope.filter(r => passes(r, f, line)).slice(0, 10);
  // The tally counts the split being viewed, minus the over/under filter
  // itself - otherwise "Over" would always read 100%.
  const pool = inScope.filter(r => passes(r, f === "over" || f === "under" ? "all" : f, line));
  const over = pool.filter(r => r.val > line).length;
  const under = pool.filter(r => r.val < line).length;

  if (!rows.length) return <p className="dim">No games logged for {title}.</p>;
  return (
    <div className="mt-hist">
      <div className="mt-hist-head">
        <b>{title}</b>
        <span className="tally">
          <span className="pos">{over} over</span> · <span className="neg">{under} under</span>
          <span className="dim"> vs {line}</span>
        </span>
      </div>
      <div className="mt-filters">
        {FILTERS.map(([k, label]) => (
          <button key={k} type="button" className={f === k ? "on" : ""} onClick={() => setF(k)}>{label}</button>
        ))}
      </div>
      <table className="mt-games">
        <thead>
          <tr><th>Date</th><th>Opp</th><th>H/A</th><th>W/L</th><th>{D.sp.usage.label}</th><th>Stat</th><th>O/U</th></tr>
        </thead>
        <tbody>
          {shown.map((r, i) => (
            <tr key={`${r.key}-${i}`}>
              <td className="l">{r.date.slice(5)}</td>
              <td>{r.opp}</td>
              <td className="dim">{r.home ? "H" : "A"}</td>
              <td className={r.wl === "W" ? "pos" : "neg"}>{r.wl || "—"}</td>
              <td>{fmt1(r.min)}</td>
              <td><b>{r.val}</b></td>
              <td className={`tone ${r.val > line ? "g" : "r"}`}>{r.val > line ? "O" : "U"}</td>
            </tr>
          ))}
          {shown.length === 0 && (
            <tr><td colSpan={7} className="dim">No games match that filter.</td></tr>
          )}
        </tbody>
      </table>
    </div>
  );
}
