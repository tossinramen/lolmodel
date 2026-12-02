// Full-page player view (NBA): every line for the player, hit rates by window, a game-by-game bar chart
// with a hover card, splits / minutes / without-a-teammate filters, and tabs for projected minutes,
// matchup, defensive rankings, injuries and same-position players against this opponent.
// Everything is computed from the board's game logs (board.json); the sims add their chance per line.
import { useMemo, useState } from "react";
import { fmt1, fmtOdds } from "../lib/format";
import { GameInjuries } from "./InjuryPanel";
import { DefenceTable } from "./MatchupPanel";

const TEAM_ID = {
  ATL: 1610612737, BOS: 1610612738, BKN: 1610612751, CHA: 1610612766, CHI: 1610612741, CLE: 1610612739,
  DAL: 1610612742, DEN: 1610612743, DET: 1610612765, GSW: 1610612744, HOU: 1610612745, IND: 1610612754,
  LAC: 1610612746, LAL: 1610612747, MEM: 1610612763, MIA: 1610612748, MIL: 1610612749, MIN: 1610612750,
  NOP: 1610612740, NYK: 1610612752, OKC: 1610612760, ORL: 1610612753, PHI: 1610612755, PHX: 1610612756,
  POR: 1610612757, SAC: 1610612758, SAS: 1610612759, TOR: 1610612761, UTA: 1610612762, WAS: 1610612764,
};
const logo = t => (TEAM_ID[t] ? `https://cdn.nba.com/logos/nba/${TEAM_ID[t]}/global/L/logo.svg` : null);
const Logo = ({ t, size = 18 }) => (logo(t)
  ? <img className="tlogo" src={logo(t)} alt={t} width={size} height={size} loading="lazy" />
  : <span className="dim">{t}</span>);
const CAT_LABEL = { pts: "PTS", reb: "REB", ast: "AST", fg3m: "3PM", pr: "PTS+REB", pa: "PTS+AST", ra: "REB+AST",
  pra: "PTS+REB+AST", stl: "STL", blk: "BLK", tov: "TO", stocks: "STL+BLK", dd: "Double-double", td: "Triple-double" };
const CAT_ORDER = ["pts", "reb", "ast", "fg3m", "pra", "pr", "pa", "ra", "stl", "blk", "stocks", "tov", "dd", "td"];
const WINDOWS = [["L5", 5], ["L10", 10], ["L15", 15], ["Season", "season"], ["H2H", "h2h"]];
const shortDate = d => { const [, m, dd] = d.split("-"); return `${+m}/${+dd}`; };
const pct = p => (p == null ? "—" : `${Math.round(p * 100)}%`);

/** Team totals for every game, keyed by date|opponent (teammates in one game share both). */
function teamTotals(D) {
  const tot = new Map();
  for (const logs of Object.values(D.logs)) {
    for (const g of logs) {
      const k = `${g[0]}|${g[1]}`;
      const t = tot.get(k) || { min: 0, fga: 0, fta: 0, tov: 0 };
      t.min += g[D.I.min] || 0; t.fga += g[D.I.fga] || 0; t.fta += g[D.I.fta] || 0; t.tov += g[D.I.tov] || 0;
      tot.set(k, t);
    }
  }
  return tot;
}

/** Usage % estimate: share of the team's possessions he used while on the floor. */
function usage(D, g, tot) {
  const t = tot.get(`${g[0]}|${g[1]}`);
  const m = g[D.I.min] || 0;
  if (!t || !m) return null;
  const mine = (g[D.I.fga] || 0) + 0.44 * (g[D.I.fta] || 0) + (g[D.I.tov] || 0);
  const team = t.fga + 0.44 * t.fta + t.tov;
  return team ? (100 * mine * (Math.max(t.min, 200) / 5)) / (m * team) : null;
}

/** Opponent stats allowed per game for every team, and their ranks (30 = allows the most), over a window. */
function defenseRanks(D, window) {
  const games = new Map();                        // team -> date -> totals its opponents put up
  for (const logs of Object.values(D.logs)) {
    for (const g of logs) {
      if (g[3] !== D.cur) continue;
      const team = g[1];
      const byDate = games.get(team) || new Map();
      const t = byDate.get(g[0]) || { pts: 0, reb: 0, ast: 0, stl: 0, blk: 0, fg3m: 0, tov: 0, fgm: 0, fga: 0, ftm: 0, fta: 0 };
      for (const f of Object.keys(t)) t[f] += g[D.I[f]] || 0;
      byDate.set(g[0], t);
      games.set(team, byDate);
    }
  }
  const per = {};
  for (const [team, byDate] of games) {
    const dates = [...byDate.keys()].sort().reverse();
    const use = window === "season" ? dates : dates.slice(0, window);
    const n = use.length || 1;
    const s = { pts: 0, reb: 0, ast: 0, stl: 0, blk: 0, fg3m: 0, tov: 0, fgm: 0, fga: 0, ftm: 0, fta: 0 };
    for (const d of use) for (const f of Object.keys(s)) s[f] += byDate.get(d)[f];
    per[team] = { pts: s.pts / n, reb: s.reb / n, ast: s.ast / n, stl: s.stl / n, blk: s.blk / n, fg3m: s.fg3m / n,
      tov: s.tov / n, fgp: s.fga ? s.fgm / s.fga : null, ftp: s.fta ? s.ftm / s.fta : null, n: use.length };
  }
  const ranks = {};
  for (const stat of ["pts", "reb", "ast", "stl", "blk", "fg3m", "tov", "fgp", "ftp"]) {
    const order = Object.keys(per).filter(t => per[t][stat] != null).sort((a, b) => per[a][stat] - per[b][stat]);
    order.forEach((t, i) => { (ranks[t] ||= {})[stat] = i + 1; });    // 1 = allows the least
  }
  return { per, ranks };
}

const rankTone = r => (r == null ? "" : r >= 21 ? "g" : r >= 11 ? "y" : "r");    // 21-30 weak defence (good for overs)

function DefenseRankings({ D, team }) {
  const [win, setWin] = useState("season");
  const all = useMemo(() => ({ season: defenseRanks(D, "season"), 7: defenseRanks(D, 7), 15: defenseRanks(D, 15) }), [D]);
  const rows = [["PTS", "Points", "pts"], ["REB", "Rebounds", "reb"], ["AST", "Assists", "ast"], ["STL", "Steals", "stl"],
    ["BLK", "Blocks", "blk"], ["3PM", "3-pointers", "fg3m"], ["TO", "Turnovers", "tov"], ["FG%", "Field goal %", "fgp"],
    ["FT%", "Free throw %", "ftp"]];
  const v = (s, x) => (x == null ? "—" : s === "fgp" || s === "ftp" ? `${Math.round(100 * x)}%` : x.toFixed(1));
  return (
    <section className="panelbox">
      <div className="sec-title">DEFENSIVE RANKINGS · {team} <span className="dim">(what opponents put up per game; #30 = allows the most)</span></div>
      <div className="seg pp-seg">
        {[["season", "Season"], [7, "L7"], [15, "L15"]].map(([k, l]) =>
          <button key={k} type="button" className={win === k ? "on" : ""} onClick={() => setWin(k)}>{l}</button>)}
      </div>
      <table className="bets pp-def">
        <thead><tr><th className="l">Stat</th><th>Avg / game</th><th>Season</th><th>L7</th><th>L15</th></tr></thead>
        <tbody>
          {rows.map(([ab, name, s]) => (
            <tr key={s}>
              <td className="l"><b>{ab}</b> <span className="dim">{name}</span></td>
              <td>{v(s, all[win].per[team]?.[s])}</td>
              {["season", 7, 15].map(k => {
                const r = all[k].ranks[team]?.[s];
                return <td key={k}><span className={`rk ${rankTone(r)}`}>{r ? `#${r}` : "—"}</span></td>;
              })}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="dim sim-note">Green #21-30 = weak defence for that stat, yellow #11-20 = mid, red #1-10 = strong. From this season's box scores on the board.</p>
    </section>
  );
}

function MinutesTab({ D, teams, simMin }) {
  return (
    <div className="pp-mins">
      {teams.map(team => {
        const roster = Object.entries(D.players).filter(([, p]) => p.t === team).map(([pid, p]) => {
          const logs = (D.logs[pid] || []).filter(g => g[3] === D.cur);
          const m = n => (logs.length ? logs.slice(0, n).reduce((a, g) => a + (g[D.I.min] || 0), 0) / Math.min(n, logs.length) : null);
          return { pid, n: p.n, pos: p.p, l5: m(5), l10: m(10), szn: m(999), sim: simMin?.get(String(pid)) };
        }).filter(r => r.szn != null).sort((a, b) => (b.sim?.min ?? b.l5 ?? 0) - (a.sim?.min ?? a.l5 ?? 0));
        return (
          <section key={team} className="panelbox">
            <div className="sec-title"><Logo t={team} /> {team} · PROJECTED MINUTES</div>
            <table className="bets">
              <thead><tr><th className="l">Player</th><th>Sims</th><th>L5</th><th>L10</th><th>Season</th></tr></thead>
              <tbody>
                {roster.map(r => (
                  <tr key={r.pid}>
                    <td className="l"><b>{r.n}</b> <span className="dim">{r.pos}</span></td>
                    <td>{r.sim ? (r.sim.plays < 0.5 ? <span className="neg">out?</span> : <b>{fmt1(r.sim.min)}</b>) : "—"}</td>
                    <td>{fmt1(r.l5)}</td><td>{fmt1(r.l10)}</td><td className="dim">{fmt1(r.szn)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        );
      })}
      {!simMin && <p className="dim sim-note">Unlock the sims (GAME SIMS) to see their minutes projection next to the recent averages.</p>}
    </div>
  );
}

function SamePosition({ D, P, opp, cat }) {
  const rows = useMemo(() => {
    const out = [];
    for (const [pid, p] of Object.entries(D.players)) {
      if (p.g !== P.g || p.t === opp) continue;
      const logs = D.logs[pid] || [], v = D.values(pid, cat);
      logs.forEach((g, i) => {
        if (g[1] !== opp || g[3] !== D.cur) return;
        const before = v.slice(i + 1, i + 11);
        if (before.length < 3) return;
        const avg = before.reduce((a, b) => a + b, 0) / before.length;
        out.push({ pid, n: p.n, t: p.t, date: g[0], min: g[D.I.min], x: v[i], avg });
      });
    }
    return out.sort((a, b) => (a.date < b.date ? 1 : -1)).slice(0, 15);
  }, [D, P.g, opp, cat]);
  const above = rows.filter(r => r.x > r.avg).length;
  return (
    <section className="panelbox">
      <div className="sec-title">{P.g === "G" ? "GUARDS" : P.g === "F" ? "FORWARDS" : "CENTERS"} VS <Logo t={opp} /> {opp} · {CAT_LABEL[cat]}
        <span className="dim"> · {above} of {rows.length} beat their own average</span></div>
      <table className="bets">
        <thead><tr><th className="l">Player</th><th>Date</th><th>Min</th><th>{CAT_LABEL[cat]}</th><th>Their avg</th><th>Vs avg</th></tr></thead>
        <tbody>
          {rows.map(r => (
            <tr key={`${r.pid}${r.date}`}>
              <td className="l"><Logo t={r.t} size={14} /> <b>{r.n}</b></td>
              <td className="dim">{shortDate(r.date)}</td><td>{r.min}</td><td><b>{r.x}</b></td><td className="dim">{fmt1(r.avg)}</td>
              <td className={r.x > r.avg ? "pos" : "neg"}>{r.x > r.avg ? "▲" : "▼"} {fmt1(Math.abs(r.x - r.avg))}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {!rows.length && <p className="dim">No {P.g} has played {opp} this season yet.</p>}
    </section>
  );
}

function BarChart({ D, pid, games, vals, line, side, cat, tot }) {
  const [hover, setHover] = useState(null);
  const W = Math.max(games.length * 62, 940), H = 240, top = 22, bottom = 40;
  const maxV = Math.max(line * 1.4, ...vals, 1);
  const y = x => top + (H - top - bottom) * (1 - x / maxV);
  const bw = Math.min(34, (W / Math.max(games.length, 1)) * 0.7);
  const hit = x => (side === "over" ? x > line : x < line);
  return (
    <div className="pp-chart" onMouseLeave={() => setHover(null)}>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" height={H} role="img" aria-label="game by game">
        <line x1="0" x2={W} y1={y(line)} y2={y(line)} className="pp-line" />
        <text x={W - 4} y={y(line) - 4} textAnchor="end" className="pp-linelab">{line}</text>
        {games.map((g, i) => {
          const cx = (i + 0.5) * (W / games.length), x = vals[i], yy = y(x);
          return (
            <g key={`${g[0]}${g[1]}`} onMouseEnter={() => setHover(i)}>
              <rect x={cx - bw / 2 - 6} y={top} width={bw + 12} height={H - top} fill="transparent" />
              <rect x={cx - bw / 2} y={yy} width={bw} height={Math.max(H - bottom - yy, 1.5)} rx="4"
                className={`pp-bar ${hit(x) ? "hit" : "miss"}${hover === i ? " on" : ""}`} />
              <text x={cx} y={yy - 5} textAnchor="middle" className="pp-val">{x}</text>
              <image href={logo(g[1]) || ""} x={cx - 8} y={H - bottom + 4} width="16" height="16" />
              <text x={cx} y={H - 6} textAnchor="middle" className="pp-date">{shortDate(g[0])}</text>
            </g>
          );
        })}
      </svg>
      {hover != null && (() => {
        const g = games[hover], x = vals[hover], u = usage(D, g, tot);
        const s = f => g[D.I[f]] ?? 0;
        const at = ((hover + 0.5) / games.length) * 100;
        // card sits beside the bar, on whichever side has room
        const pos = at > 55 ? { right: `${100 - at + 3}%` } : { left: `${at + 3}%` };
        return (
          <div className="pp-tip" style={pos}>
            <div className="pp-tip-h"><Logo t={g[1]} /> {g[2] ? "vs" : "@"} <b>{g[1]}</b> <span className="dim">{g[0]}</span>
              <span className={g[5] === "W" ? "pos" : "neg"}> {g[5]}</span></div>
            <div className="pp-tip-row"><span>Minutes</span><b>{s("min")}</b></div>
            <div className="pp-tip-row"><span>Usage % (est.)</span><b>{u == null ? "—" : `${u.toFixed(1)}%`}</b></div>
            <div className="pp-tip-row"><span>{CAT_LABEL[cat]}</span><b className={hit(x) ? "pos" : "neg"}>{x} <span className="dim">vs {line}</span></b></div>
            {(cat === "reb" || cat === "ra" || cat === "pr" || cat === "pra") &&
              <div className="pp-tip-row"><span>OREB / DREB</span><b>{s("oreb")} / {s("dreb")}</b></div>}
            <div className="pp-tip-row"><span>FG</span><b>{s("fgm")}-{s("fga")}</b></div>
            <div className="pp-tip-row"><span>3PT</span><b>{s("fg3m")}-{s("fg3a")}</b></div>
            <div className="pp-tip-row"><span>FT</span><b>{s("ftm")}-{s("fta")}</b></div>
            <div className="pp-tip-sub">FULL GAME</div>
            <div className="pp-tip-grid">
              {[["PTS", "pts"], ["REB", "reb"], ["AST", "ast"], ["STL", "stl"], ["BLK", "blk"], ["TO", "tov"]].map(([l, f]) =>
                <span key={f}><small>{l}</small><b>{s(f)}</b></span>)}
            </div>
          </div>
        );
      })()}
    </div>
  );
}

export function PlayerPage({ D, row, side: side0, sim, simMin, onClose }) {
  const P = D.players[row.pid] || {};
  const opp = row.opp, game = D.gamesById?.[row.game];
  const lines = useMemo(() => D.bookRows.filter(r => r.pid === row.pid && r.game === row.game), [D, row.pid, row.game]);
  const cats = CAT_ORDER.filter(c => lines.some(r => r.cat === c));
  const [cat, setCat] = useState(row.cat);
  const catLines = lines.filter(r => r.cat === cat).sort((a, b) => a.line - b.line);
  const mainLine = (catLines.find(r => r.main) || catLines[0] || row).line;
  const [lineSel, setLineSel] = useState(row.line);
  const line = catLines.some(r => r.line === lineSel) ? lineSel : mainLine;
  const [side, setSide] = useState(side0 || "over");
  const [win, setWin] = useState(10);
  const [split, setSplit] = useState("all");
  const [min25, setMin25] = useState(false);
  const [without, setWithout] = useState("");
  const [tab, setTab] = useState("minutes");
  const tot = useMemo(() => teamTotals(D), [D]);

  const logs = D.logs[row.pid] || [], allVals = D.values(row.pid, cat);
  const mateKeys = useMemo(() => (without ? new Set((D.logs[without] || []).map(g => `${g[0]}|${g[1]}`)) : null), [D, without]);
  const mateFirst = useMemo(() => {
    if (!without) return null;
    const shared = logs.filter(g => mateKeys.has(`${g[0]}|${g[1]}`)).map(g => g[0]).sort();
    return shared[0] || null;
  }, [logs, mateKeys, without]);
  const filtered = logs.map((g, i) => [g, allVals[i]]).filter(([g]) =>
    (split === "all" || (split === "home" ? g[2] : !g[2])) && (!min25 || (g[D.I.min] || 0) >= 25) &&
    (!without || (!mateKeys.has(`${g[0]}|${g[1]}`) && mateFirst && g[0] >= mateFirst)));
  const pick = w => (w === "h2h" ? filtered.filter(([g]) => g[1] === opp)
    : w === "season" ? filtered.filter(([g]) => g[3] === D.cur) : filtered.slice(0, w));
  const hitOf = xs => (xs.length ? xs.filter(([, v]) => (side === "over" ? v > line : v < line)).length / xs.length : null);
  const avgOf = xs => (xs.length ? xs.reduce((a, [, v]) => a + v, 0) / xs.length : null);
  const shown = pick(win).slice().reverse();                // oldest -> newest, left to right
  const cur = catLines.find(r => r.line === line);
  const s = sim?.get(`${row.game}|${row.pid}|${cat}|${line}`);
  const mates = Object.entries(D.players).filter(([pid, p]) => p.t === P.t && pid !== String(row.pid))
    .map(([pid, p]) => ({ pid, n: p.n, gp: (D.logs[pid] || []).filter(g => g[3] === D.cur).length }))
    .filter(m => m.gp > 0).sort((a, b) => b.gp - a.gp);
  const injGame = (D.injury_games || []).find(g => (g.home === P.t && g.away === opp) || (g.away === P.t && g.home === opp));

  return (
    <div className="pp-overlay" role="dialog" aria-label={`${P.n} player page`} onClick={e => e.target === e.currentTarget && onClose()}>
      <div className="pp">
        <header className="pp-head">
          <button type="button" className="linkbtn" onClick={onClose}>‹ Back to props</button>
          <div className="pp-who">
            {P.img && <img className="pp-photo" src={P.img} alt="" />}
            <div>
              <div className="dim">{game ? `${game.away} @ ${game.home} · ${game.date} ${game.time || ""}` : `vs ${opp}`}</div>
              <h2><Logo t={P.t} size={24} /> {P.n} <span className="dim">{P.p}</span></h2>
              <div><b>{CAT_LABEL[cat]}</b> · {side === "over" ? "Over" : "Under"} {line}</div>
            </div>
          </div>
          <div className="pp-pricebox">
            <span className="seg">
              {["over", "under"].map(sd => <button key={sd} type="button" className={side === sd ? "on" : ""} onClick={() => setSide(sd)}>{sd === "over" ? "Over" : "Under"}</button>)}
            </span>
            <select value={line} onChange={e => setLineSel(parseFloat(e.target.value))} aria-label="Line">
              {catLines.map(r => <option key={r.line} value={r.line}>{r.line}{r.main ? " (main)" : " (alt)"}</option>)}
            </select>
            {(cur?.books || []).map(b => (
              <span key={b.b} className="chip">{b.b} o {fmtOdds(b.o)} · u {fmtOdds(b.u)}</span>
            ))}
            {s && <span className={`chip sim ${s.over > 0.5 === (side === "over") ? "pos" : "neg"}`}>
              Sims {pct(side === "over" ? s.over : 1 - s.over)} · median {s.med}</span>}
          </div>
        </header>

        <div className="pp-cats">
          {cats.map(c => {
            const m = lines.find(r => r.cat === c && r.main) || lines.find(r => r.cat === c);
            return <button key={c} type="button" className={c === cat ? "on" : ""} onClick={() => { setCat(c); setLineSel(null); }}>
              {CAT_LABEL[c]}<small>{m?.line}</small></button>;
          })}
        </div>

        <div className="pp-filters">
          <span className="seg">
            {[["all", "All"], ["home", "Home"], ["away", "Away"]].map(([k, l]) =>
              <button key={k} type="button" className={split === k ? "on" : ""} onClick={() => setSplit(k)}>{l}</button>)}
          </span>
          <label className="toggle"><input type="checkbox" checked={min25} onChange={e => setMin25(e.target.checked)} /><i />Minutes 25+</label>
          <label className="pp-wo">Without
            <select value={without} onChange={e => setWithout(e.target.value)}>
              <option value="">nobody</option>
              {mates.map(m => <option key={m.pid} value={m.pid}>{m.n}</option>)}
            </select>
          </label>
          {without && <span className="dim">games he played while {D.players[without]?.n} sat</span>}
        </div>

        <div className="pp-windows">
          {WINDOWS.map(([l, w]) => {
            const xs = pick(w), h = hitOf(xs);
            return (
              <button key={l} type="button" className={`pp-win${win === w ? " on" : ""}`} onClick={() => setWin(w)}>
                <span>{l}</span><b className={h == null ? "" : h >= 0.6 ? "pos" : h >= 0.5 ? "" : "neg"}>{pct(h)}</b>
                <small>{xs.length ? `avg ${fmt1(avgOf(xs))} · ${xs.length} g` : "no games"}</small>
              </button>
            );
          })}
        </div>

        <section className="panelbox">
          <div className="sec-title">{WINDOWS.find(([, w]) => w === win)?.[0]} · {pct(hitOf(pick(win)))} {side} {line}
            <span className="dim"> · avg {fmt1(avgOf(pick(win)))} · hover a bar for the full game</span></div>
          {shown.length
            ? <BarChart D={D} pid={row.pid} games={shown.map(([g]) => g)} vals={shown.map(([, v]) => v)} line={line} side={side} cat={cat} tot={tot} />
            : <p className="dim">No games match these filters.</p>}
        </section>

        <div className="pp-tabs seg">
          {[["minutes", "Minutes"], ["matchup", "Matchup"], ["defense", "Defense"], ["injuries", "Injuries"], ["position", "Same position vs " + opp]].map(([k, l]) =>
            <button key={k} type="button" className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}
        </div>
        {tab === "minutes" && <MinutesTab D={D} teams={[P.t, opp]} simMin={simMin} />}
        {tab === "matchup" && (
          <section className="panelbox">
            <div className="sec-title"><Logo t={opp} /> {opp} DEFENCE VS {P.g === "G" ? "GUARDS" : P.g === "F" ? "FORWARDS" : "CENTERS"}</div>
            <DefenceTable D={D} team={opp} slot={D.sp.positions.includes(P.p) ? P.p : D.sp.positions.includes(P.g) ? P.g : D.sp.positions[0]} side={side} />
          </section>
        )}
        {tab === "defense" && <DefenseRankings D={D} team={opp} />}
        {tab === "injuries" && (
          <section className="panelbox">
            <div className="sec-title">INJURIES · THIS GAME</div>
            {injGame ? <GameInjuries game={injGame} /> : <p className="dim">No injury report for this game yet.</p>}
          </section>
        )}
        {tab === "position" && <SamePosition D={D} P={P} opp={opp} cat={cat} />}
      </div>
    </div>
  );
}
