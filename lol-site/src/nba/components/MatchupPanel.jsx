import { useMemo, useState } from "react";
import { normalize } from "../lib/board";
import { fmt1 } from "../lib/format";
import { heatStep } from "./cells";

const POS5 = ["PG", "SG", "SF", "PF", "C"];
// What the defence table shows, in the order asked for.
const DEF_CATS = [["pts", "PTS"], ["fg_pct", "FG%"], ["ft_pct", "FT%"], ["fg3m", "3PM"],
  ["reb", "REB"], ["ast", "AST"], ["stl", "STL"], ["pa", "P+A"], ["blk", "BLK"],
  ["pra", "PRA"], ["pr", "P+R"], ["ra", "R+A"]];

/** Rank 1 allows the least, so a high rank is good for an over and bad for an under. */
const rankTone = (rank, side) => {
  if (!rank) return "mid";
  const good = side === "over" ? (rank - 1) / 29 : 1 - (rank - 1) / 29;
  return heatStep(0.5 + (good - 0.5) * 0.8);
};

function DefenceTable({ D, team, slot, side }) {
  const rec = D.defense5 && D.defense5[team] && D.defense5[team][slot];
  if (!rec) return <p className="dim">No defensive splits for {team} vs {slot} yet.</p>;
  const lg = (D.league5 && D.league5[slot]) || {};
  return (
    <table className="mt-def">
      <thead>
        <tr><th>Allowed to {slot}</th><th>Per game</th><th>Rank</th><th>Lg avg</th></tr>
      </thead>
      <tbody>
        {DEF_CATS.filter(([k]) => rec[k]).map(([k, label]) => {
          const rank = rec[k][0], val = rec[k][1];
          return (
            <tr key={k}>
              <td className="l">{label}</td>
              <td>{val == null ? "—" : fmt1(val)}</td>
              <td className={`rankcell ${rankTone(rank, side)}`}>{rank || "—"}</td>
              <td className="dim">{lg[k] == null ? "—" : fmt1(lg[k])}</td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function Lineup({ D, team, side }) {
  const all = (side && side.players) || [];
  const starters = all.filter(p => POS5.includes(p.pos));
  const others = all.filter(p => !POS5.includes(p.pos));
  const inj = (D.injuries || []).filter(i => i.team === team);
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
      {others.length > 0 && (
        <ul className="mt-five">
          {others.map(p => (
            <li key={p.name} className="out">
              <span className="slot">{p.pos}</span>{p.name}
              {p.inj && <span className="tag inj">{p.inj}</span>}
            </li>
          ))}
        </ul>
      )}
      {inj.length > 0 && (
        <div className="mt-inj">
          <div className="grp">Injury report</div>
          {inj.map(i => (
            <div key={i.player} className="mt-inj-row">
              <span>{i.player}</span>
              <span className="dim">{i.injury}</span>
              <span className="tag inj">{i.status}</span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function Depth({ D, team, slot }) {
  const rows = (D.depth && D.depth[team]) || [];
  if (!rows.length) return null;
  return (
    <div className="mt-depth">
      <div className="grp">{team} rotation by minutes</div>
      <ul>
        {rows.map(p => (
          <li key={p.pid} className={p.slot === slot ? "on" : ""}>
            <span className="slot">{p.slot || "—"}</span>
            <span className="nm">{p.n}</span>
            <span className="dim">{p.mpg} mpg · {p.gp} gp</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

const FILTERS = [["all", "All"], ["home", "Home"], ["away", "Away"],
  ["win", "Win"], ["loss", "Loss"], ["over", "Over"], ["under", "Under"]];

const keep = (r, f, line) =>
  f === "all" ||
  (f === "home" && r.home) || (f === "away" && !r.home) ||
  (f === "win" && r.wl === "W") || (f === "loss" && r.wl === "L") ||
  (f === "over" && r.val > line) || (f === "under" && r.val < line);

function History({ D, pid, cat, line, title }) {
  const [f, setF] = useState("all");
  const rows = useMemo(() => {
    const logs = D.logs[pid] || [], v = D.values(pid, cat);
    return logs.map((g, i) => ({
      date: g[0], opp: g[1], home: !!g[2], wl: g[5], min: g[D.I.min], val: v[i],
    }));
  }, [D, pid, cat]);

  const shown = rows.filter(r => keep(r, f, line)).slice(0, 10);
  // The tally counts the same split being viewed, minus the over/under filter
  // itself - otherwise "Over" would always read 100%.
  const pool = rows.filter(r => keep(r, f === "over" || f === "under" ? "all" : f, line));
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
          <tr><th>Date</th><th>Opp</th><th>H/A</th><th>W/L</th><th>MIN</th><th>Stat</th><th>O/U</th></tr>
        </thead>
        <tbody>
          {shown.map((r, i) => (
            <tr key={`${r.date}-${i}`}>
              <td className="l">{r.date.slice(5)}</td>
              <td>{r.opp}</td>
              <td className="dim">{r.home ? "H" : "A"}</td>
              <td className={r.wl === "W" ? "pos" : "neg"}>{r.wl || "—"}</td>
              <td>{fmt1(r.min)}</td>
              <td><b>{r.val}</b></td>
              <td className={r.val > line ? "pos" : "neg"}>{r.val > line ? "O" : "U"}</td>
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

export function MatchupPanel({ D, row, side, onClose }) {
  const P = D.players[row.pid] || {};
  const myTeam = P.t;
  const opp = row.opp;
  const [slot, setSlot] = useState(POS5.includes(P.p) ? P.p : "C");

  const game = (D.lineups || []).find(g =>
    (g.home === myTeam && g.away === opp) || (g.away === myTeam && g.home === opp));
  const mySide = game && (game.home === myTeam ? game.sides.home : game.sides.away);
  const oppSide = game && (game.home === opp ? game.sides.home : game.sides.away);

  // Who lines up opposite at this slot, so their recent form is comparable.
  const counterpart = useMemo(() => {
    const posted = oppSide && oppSide.players && oppSide.players.find(p => p.pos === slot);
    if (!posted) return null;
    const key = normalize(posted.name);
    const hit = Object.keys(D.players).find(id => normalize(D.players[id].n) === key);
    return hit ? { pid: hit, n: D.players[hit].n } : { pid: null, n: posted.name };
  }, [D, oppSide, slot]);

  return (
    <aside className="parlay matchup" role="dialog" aria-label="Matchup">
      <header>
        <b>MATCHUP</b>
        <span className="dim">
          {P.n} · {myTeam} vs {opp}{game ? ` · ${game.time}` : ""}
        </span>
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
      </header>

      <div className="mt-body">
        <History D={D} pid={row.pid} cat={row.cat} line={row.c.L} title={`${P.n} · last games`} />

        <div className="mt-slots">
          <span className="grp">{opp} defence vs</span>
          {POS5.map(s => (
            <button key={s} type="button" className={s === slot ? "on" : ""}
              onClick={() => setSlot(s)}>{s}</button>
          ))}
        </div>
        <DefenceTable D={D} team={opp} slot={slot} side={side} />

        {counterpart && counterpart.pid && (
          <History D={D} pid={counterpart.pid} cat={row.cat} line={row.c.L}
            title={`${counterpart.n} · opposite ${slot}`} />
        )}
        {counterpart && !counterpart.pid && (
          <p className="dim">Opposite {slot} is {counterpart.n} — no game log on the board for them.</p>
        )}

        <div className="mt-lineups">
          <Lineup D={D} team={myTeam} side={mySide} />
          <Lineup D={D} team={opp} side={oppSide} />
        </div>
        {!game && <p className="dim">Rotowire has not posted a lineup for this game yet.</p>}

        <div className="mt-depths">
          <Depth D={D} team={myTeam} slot={slot} />
          <Depth D={D} team={opp} slot={slot} />
        </div>
      </div>
    </aside>
  );
}
