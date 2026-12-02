// Full-page player view (NBA): every line for the player, hit rates by window, a game-by-game bar chart
// with a hover card, splits / minutes / without-a-teammate filters, and tabs for projected minutes,
// matchup, defensive rankings, injuries and same-position players against this opponent.
// Everything is computed from the board's game logs (board.json); the sims add their chance per line.
import { useEffect, useMemo, useState } from "react";
import { fmt1, fmtOdds } from "../lib/format";
import { GameInjuries } from "./InjuryPanel";
import { DefenceTable } from "./MatchupPanel";

const ESPN_SLUG = { GSW: "gs", NOP: "no", NYK: "ny", SAS: "sa", UTA: "utah", WAS: "wsh" };
const logo = t => (t ? `https://a.espncdn.com/i/teamlogos/nba/500/${ESPN_SLUG[t] || t.toLowerCase()}.png` : null);
const Logo = ({ t, size = 26 }) => (t
  ? <img className="tlogo" src={logo(t)} alt={t} title={t} width={size} height={size} loading="lazy" />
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
              <td className="l"><Logo t={r.t} size={22} /> <b>{r.n}</b></td>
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

function BarChart({ games, vals, line, side, hover, setHover }) {
  const W = Math.max(games.length * 64, 900), H = 330, top = 26, bottom = 52;
  const maxV = Math.max(line * 1.4, ...vals, 1);
  const y = x => top + (H - top - bottom) * (1 - x / maxV);
  const bw = Math.min(34, (W / Math.max(games.length, 1)) * 0.7);
  const hit = x => (side === "over" ? x > line : x < line);
  return (
    <div className="pp-chart">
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
              <image href={logo(g[1]) || ""} x={cx - 13} y={H - bottom + 3} width="26" height="26" />
              <text x={cx} y={H - 6} textAnchor="middle" className="pp-date">{shortDate(g[0])}</text>
            </g>
          );
        })}
      </svg>
    </div>
  );
}


// ---- shots (ESPN play-by-play, nba/nbaprops/espn_shots.py): x 0-50 ft across, hoop at (25, 1), baseline y ~ -4.25
const HOOP_Y = 1.0;
const ZONES = [["rim", "Restricted area"], ["paint", "In the paint (non-RA)"], ["mid", "Mid-range"], ["corner3", "Corner 3"], ["above3", "Above the break 3"]];
function zoneOf(x, y, three) {
  const d = Math.hypot(x - 25, y - HOOP_Y);
  if (three) return y <= HOOP_Y - 5.25 + 14 ? "corner3" : "above3";
  if (d <= 4) return "rim";
  if (Math.abs(x - 25) <= 8 && y <= HOOP_Y - 5.25 + 19) return "paint";
  return "mid";
}
const TYPE_GROUPS = [
  ["Pull-ups & step-backs", /pullup|pull-up|step back|fade|turnaround jump/i],
  ["Drives & floaters", /driving|running|floating/i],
  ["Cuts", /cutting/i],
  ["Lobs", /alley oop/i],
  ["Putbacks & tips", /tip|putback/i],
  ["Post & hooks", /hook|post/i],
  ["Spot-up jumpers", /^jump shot$/i],
];
const groupOf = t => (TYPE_GROUPS.find(([, re]) => re.test(t)) || ["Other layups & dunks"])[0];

function useShots() {
  const [j, setJ] = useState(null);
  useEffect(() => {
    let live = true;
    fetch("/nba_shots.json", { cache: "no-store" }).then(r => (r.ok ? r.json() : null)).then(x => live && setJ(x)).catch(() => {});
    return () => { live = false; };
  }, []);
  return j;
}

function Court({ shots }) {
  // half court, 50 x 47 ft, baseline at the top; y runs down the court
  const X = x => x * 10, Y = y => (y - HOOP_Y + 5.25) * 10;
  const arc3 = (() => {
    const r = 23.75, yc = Y(HOOP_Y), corner = Math.sqrt(r * r - 22 * 22);
    return `M ${X(3)} ${Y(-4.25)} L ${X(3)} ${yc + corner * 10} A ${r * 10} ${r * 10} 0 0 0 ${X(47)} ${yc + corner * 10} L ${X(47)} ${Y(-4.25)}`;
  })();
  return (
    <svg className="pp-court" viewBox={`0 0 500 ${10 * 37}`} role="img" aria-label="shot chart">
      <rect x="0" y="0" width="500" height="370" className="c-floor" />
      <rect x={X(17)} y="0" width="160" height="190" className="c-line" />
      <circle cx={X(25)} cy={Y(HOOP_Y)} r="7.5" className="c-line" />
      <path d={`M ${X(21)} ${Y(HOOP_Y)} A 40 40 0 0 0 ${X(29)} ${Y(HOOP_Y)}`} className="c-line" />
      <path d={arc3} className="c-line" />
      <circle cx={X(25)} cy="190" r="60" className="c-line" />
      {shots.map((s, i) => (s[4]
        ? <circle key={i} cx={X(s[2])} cy={Y(Math.min(s[3], 35))} r="5" className="c-make" />
        : <g key={i} className="c-miss"><line x1={X(s[2]) - 4} y1={Y(Math.min(s[3], 35)) - 4} x2={X(s[2]) + 4} y2={Y(Math.min(s[3], 35)) + 4} />
            <line x1={X(s[2]) - 4} y1={Y(Math.min(s[3], 35)) + 4} x2={X(s[2]) + 4} y2={Y(Math.min(s[3], 35)) - 4} /></g>))}
    </svg>
  );
}

function GameDetails({ D, g, x, line, side, cat, tot, fouls }) {
  if (!g) return null;
  const u = usage(D, g, tot);
  const hit = v => (side === "over" ? v > line : v < line);
  {
    const s = f => g[D.I[f]] ?? 0;
        return (
          <div className="pp-tip">
            <div className="pp-tip-h"><Logo t={g[1]} /> {g[2] ? "vs" : "@"} <b>{g[1]}</b> <span className="dim">{g[0]}</span>
              <span className={g[5] === "W" ? "pos" : "neg"}> {g[5]}</span></div>
            <div className="pp-tip-row"><span>Minutes</span><b>{s("min")}</b></div>
            <div className="pp-tip-row"><span>Usage % (est.)</span><b>{u == null ? "—" : `${u.toFixed(1)}%`}</b></div>
            <div className="pp-tip-row"><span>Fouls</span><b>{fouls?.[g[0]] ?? "—"}</b></div>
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
  }
}

function ShotsTab({ D, pid, opp, data }) {
  const [range, setRange] = useState("season");
  if (!data) return <p className="dim">Loading shots…</p>;
  const all = data.players[String(pid)] || [];
  if (!all.length) return <p className="dim">No shot data for him this season yet.</p>;
  const dates = [...new Set(all.map(s => s[0]))].sort().reverse();
  const last10 = new Set(dates.slice(0, 10));
  const shots = all.filter(s => range === "season" || (range === "l10" ? last10.has(s[0]) : s[1] === opp));
  const z = {};
  for (const s of shots) { const k = zoneOf(s[2], s[3], s[5]); (z[k] ||= [0, 0]); z[k][0] += s[4]; z[k][1] += 1; }
  // opponent zone defence: FG% allowed per zone, ranked (30 = allows the best shooting = weakest)
  const defRank = {};
  for (const [k] of ZONES) {
    const order = Object.entries(data.defense).filter(([, v]) => v[k]?.[1]).map(([t, v]) => [t, v[k][0] / v[k][1]]).sort((a, b) => a[1] - b[1]);
    order.forEach(([t], i) => { (defRank[t] ||= {})[k] = i + 1; });
  }
  const groups = {};
  for (const s of shots) { const g = groupOf(data.types[s[6]] || ""); (groups[g] ||= [0, 0]); groups[g][0] += s[4]; groups[g][1] += 1; }
  const n = shots.length || 1;
  const rk = r => (r == null ? "" : r >= 21 ? "g" : r >= 11 ? "y" : "r");
  return (
    <div className="pp-shots">
      <section className="panelbox">
        <div className="sec-title">SHOT CHART · {shots.length} SHOTS · {shots.filter(s => s[4]).length} MADE
          <span className="dim"> · ESPN play-by-play</span></div>
        <div className="seg pp-seg">
          {[["season", "Season"], ["l10", "Last 10 games"], ["opp", `vs ${opp}`]].map(([k, l]) =>
            <button key={k} type="button" className={range === k ? "on" : ""} onClick={() => setRange(k)}>{l}</button>)}
        </div>
        <Court shots={shots} />
      </section>
      <section className="panelbox">
        <div className="sec-title">ZONES VS <Logo t={opp} /> {opp} DEFENCE</div>
        <table className="bets pp-def">
          <thead><tr><th className="l">Zone</th><th>Share</th><th>His FG%</th><th>{opp} rank</th></tr></thead>
          <tbody>
            {ZONES.map(([k, label]) => {
              const v = z[k], r = defRank[opp]?.[k];
              return (
                <tr key={k}>
                  <td className="l">{label}<span className="pp-sharebar" style={{ width: `${Math.round(100 * (v ? v[1] : 0) / n)}%` }} /></td>
                  <td>{v ? `${Math.round(100 * v[1] / n)}%` : "—"}</td>
                  <td>{v ? `${Math.round(100 * v[0] / v[1])}%` : "—"}</td>
                  <td><span className={`rk ${rk(r)}`}>{r ? `#${r}` : "—"}</span></td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p className="dim sim-note">Rank = how well opponents shoot in that zone against {opp}: green #21-30 weak, yellow #11-20 mid, red #1-10 elite.</p>
        <div className="sec-title" style={{ marginTop: 14 }}>SHOT TYPES</div>
        <table className="bets">
          <thead><tr><th className="l">Type</th><th>Share</th><th>FG%</th><th>Made / tried</th></tr></thead>
          <tbody>
            {Object.entries(groups).sort((a, b) => b[1][1] - a[1][1]).map(([g, [m, a]]) => (
              <tr key={g}><td className="l">{g}</td><td>{Math.round(100 * a / n)}%</td><td>{Math.round(100 * m / a)}%</td><td className="dim">{m}/{a}</td></tr>
            ))}
          </tbody>
        </table>
        <p className="dim sim-note">Grouped from ESPN's shot descriptions. Spot-up = a plain jump shot (no dribble move recorded), the closest stand-in for catch-and-shoot.</p>
      </section>
    </div>
  );
}

function GameCard({ game, simGame, team }) {
  if (!game) return null;
  const m = simGame?.market, w = simGame?.win, sc = simGame?.score;
  const am = o => (o == null ? "—" : (1 + (o > 0 ? o / 100 : 100 / -o)).toFixed(2));
  const spr = sp => (sp == null ? "—" : sp === 0 ? "PK" : sp > 0 ? `${game.home} −${sp}` : `${game.away} −${-sp}`);
  return (
    <section className="panelbox pp-game">
      <div className="sec-title">GAME · {game.time || ""}</div>
      <div className="pp-teams">
        {[["away", game.away], ["home", game.home]].map(([k, t]) => (
          <div key={k} className={`pp-team${t === team ? " me" : ""}`}>
            <Logo t={t} size={44} />
            <b>{t}</b>
            <span className="pp-winp">{w ? `${Math.round(100 * w[k])}%` : "—"}</span>
            <small className="dim">{sc ? `proj ${Math.round(sc[k].m)}` : ""}</small>
          </div>
        ))}
      </div>
      <div className="pp-odds">
        <span><small>Spread</small><b>{spr(m?.spread)}</b></span>
        <span><small>Total</small><b>{m?.total ?? "—"}</b></span>
        <span><small>{game.away} ML</small><b>{am(m?.ml_away)}</b></span>
        <span><small>{game.home} ML</small><b>{am(m?.ml_home)}</b></span>
      </div>
      <p className="dim sim-note">{w ? "Win % from 5,000 sims" : "Unlock the sims (GAME SIMS) for win %, projected score and odds."}{m?.book ? ` · odds ${m.book}` : ""}</p>
    </section>
  );
}

export function PlayerPage({ D, row, side: side0, sim, simMin, simGames, onClose }) {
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
  const [win, setWinRaw] = useState(10);
  const setWin = w => { setWinRaw(w); setHover(null); };
  const [split, setSplit] = useState("all");
  const [min25, setMin25] = useState(false);
  const [without, setWithout] = useState("");
  const [tab, setTab] = useState("minutes");
  const tot = useMemo(() => teamTotals(D), [D]);
  const shotsData = useShots();
  const [hover, setHover] = useState(null);
  // lock the board behind while the page is open (no double scroll / rubber-banding)
  useEffect(() => {
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.body.style.overflow = prev; };
  }, []);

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
            {(() => {
              // ESPN's headshot (cdn.nba.com refuses this connection); NBA's as a fallback
              const eid = shotsData?.espn_id?.[String(row.pid)];
              const src = eid ? `https://a.espncdn.com/i/headshots/nba/players/full/${eid}.png` : P.img;
              return src ? <img className="pp-photo" src={src} alt="" onError={e => { if (P.img && e.currentTarget.src !== P.img) e.currentTarget.src = P.img; }} /> : null;
            })()}
            <div>
              <div className="dim">{game ? `${game.away} @ ${game.home} · ${game.date} ${game.time || ""}` : `vs ${opp}`}</div>
              <h2><Logo t={P.t} size={36} /> {P.n} <span className="dim">{P.p}</span></h2>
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

        <div className="pp-grid">
        <div className="pp-main">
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
            ? <BarChart games={shown.map(([g]) => g)} vals={shown.map(([, v]) => v)} line={line} side={side}
                hover={hover} setHover={setHover} />
            : <p className="dim">No games match these filters.</p>}
        </section>
        </div>
        <aside className="pp-side">
          <GameCard game={game} simGame={simGames?.get(row.game)} team={P.t} />
          <section className="panelbox">
            <div className="sec-title">GAME DETAILS <span className="dim">· hover a bar</span></div>
            {shown.length ? (() => {
              const i = hover ?? shown.length - 1;
              return <GameDetails D={D} g={shown[i]?.[0]} x={shown[i]?.[1]} line={line} side={side} cat={cat} tot={tot}
                fouls={shotsData?.fouls?.[String(row.pid)]} />;
            })() : <p className="dim">—</p>}
          </section>
        </aside>
        </div>

        <div className="pp-tabs seg">
          {[["minutes", "Minutes"], ["shots", "Shots"], ["matchup", "Matchup"], ["defense", "Defense"], ["injuries", "Injuries"], ["position", "Same position vs " + opp]].map(([k, l]) =>
            <button key={k} type="button" className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{l}</button>)}
        </div>
        {tab === "minutes" && <MinutesTab D={D} teams={[P.t, opp]} simMin={simMin} />}
        {tab === "shots" && <ShotsTab D={D} pid={row.pid} opp={opp} data={shotsData} />}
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
