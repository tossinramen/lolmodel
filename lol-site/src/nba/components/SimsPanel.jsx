import { useEffect, useMemo, useState } from "react";
import { useDraggable } from "../lib/useDraggable";
import { dateLabel } from "../lib/format";

// The week's game sims (/nfl_sims.json, python -m nflsim.run) and this
// season's past results (/nfl_past.json, python -m nflsim.past). Each file
// is fetched once, the first time it is needed.
const cache = {};
function useJson(url, enabled = true) {
  const [data, setData] = useState(cache[url] || null);
  const [err, setErr] = useState(null);
  useEffect(() => {
    if (!enabled || cache[url]) return;
    fetch(url, { cache: "no-store" })
      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then(j => { cache[url] = j; setData(j); })
      .catch(setErr);
  }, [url, enabled]);
  return [data, err];
}

/** prop (pid, cat, line) -> simulated P(over), for the board's SIM % column. */
export function useSimIndex(enabled) {
  const [sims] = useJson("/nfl_sims.json", enabled);
  return useMemo(() => {
    const idx = new Map();
    for (const g of sims?.games || []) {
      for (const p of g.players) for (const o of p.props) idx.set(`${p.pid}|${o.cat}|${o.line}`, { over: o.over, med: o.med });
    }
    return idx;
  }, [sims]);
}

const pct = p => `${Math.round(p * 100)}%`;
const pct1 = p => `${(p * 100).toFixed(1)}%`;
const signed = x => (x > 0 ? `+${x}` : `${x}`);
const odds = o => (o == null ? "—" : o > 0 ? `+${o}` : `${o}`);
const decimal = o => (o == null ? null : 1 + (o > 0 ? o / 100 : 100 / -o));
// Colour means value, not likelihood: green when the sim's chance beats the
// price by 3%+ of the stake, red when it trails it by 3%+, plain in between.
const evTone = ev => (ev == null ? "" : ev >= 0.03 ? "g" : ev <= -0.03 ? "r" : "");
const evText = ev => (ev == null ? "—" : `${ev >= 0 ? "+" : ""}${(ev * 100).toFixed(1)}%`);
const teamBy = (g, m) => (Math.abs(m) < 0.05 ? "even" : m > 0 ? `${g.home} by ${m.toFixed(1)}` : `${g.away} by ${(-m).toFixed(1)}`);
// nflverse spread: positive = home favoured by that many
const favLine = (g, sp) => (sp == null ? "no line" : sp === 0 ? "pick'em" : sp > 0 ? `${g.home} −${sp}` : `${g.away} −${-sp}`);

const CAT = { pyd: "Pass Yds", ptd: "Pass TD", cmp: "Cmp", att: "Att", int: "INT", ryd: "Rush Yds", car: "Car",
  rec: "Rec", tgt: "Tgt", reyd: "Rec Yds", rry: "Rush+Rec", pry: "Pass+Rush", td: "Anytime TD", rtd: "Rush TD", retd: "Rec TD" };

/** GAME SIMS (this week) or PAST SIMS (a finished week you pick), as a draggable popup. */
export function SimsPanel({ mode = "week", onClose }) {
  const drag = useDraggable();
  const past = mode === "past";
  return (
    <aside className={`parlay modal simpop${past ? " pastpop" : ""}`} ref={drag.ref} style={drag.style}
      role="dialog" aria-label={past ? "Past sims" : "Game sims"}>
      <header onMouseDown={drag.onMouseDown}>
        <b>{past ? "PAST SIMS" : "GAME SIMS"}</b>
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
      </header>
      {past ? <PastResults /> : <ThisWeek />}
    </aside>
  );
}

function ThisWeek() {
  const [sims, err] = useJson("/nfl_sims.json");
  const [sel, setSel] = useState(null);
  if (err) return <p className="dim sim-empty">No sims yet. Run <code>python -m nflsim.run</code> from nfl/.</p>;
  if (!sims) return <p className="dim sim-empty">Loading sims…</p>;
  const games = sims.games;
  const g = games.find(x => x.id === sel) || games[0];
  return (
    <>
      <div className="sim-sub dim">week {sims.meta.week} · {sims.meta.sims.toLocaleString()} sims per game · updated {sims.meta.generated}</div>
      <div className="sim-body">
        <nav className="sim-list">
          {games.map(x => <GameCard key={x.id} x={x} on={x === g} onClick={() => setSel(x.id)} />)}
        </nav>
        {g && <GameDetail key={g.id} g={g} />}
      </div>
    </>
  );
}

/** The sim's four calls on one game, each with its own result once it's played:
 *  who wins, which side of the spread, which side of the total, and the best bet. */
function callsOf(x) {
  const m = x.market || {};
  const win = x.win.home >= x.win.away;
  const c = x.calls || {};
  const res = r => (r === "W" ? true : r === "L" ? false : null);
  const side = (bets, type, a, b) => {
    const A = bets.find(t => t.type === type && t.side === a), B = bets.find(t => t.type === type && t.side === b);
    return A && B ? (A.p >= B.p ? A : B) : null;
  };
  const bets = m.bets || [];
  const ats = c.ats || side(bets, "spread", "home", "away");
  const ou = c.ou || side(bets, "total", "over", "under");
  const best = m.best && m.best.ev > 0 ? m.best : null;
  return [
    { k: "Winner", v: `${win ? x.home : x.away} ${pct(Math.max(x.win.home, x.win.away))}`, ok: c.pick_right ?? null },
    ats && { k: "Spread", v: `${ats.label} ${pct(ats.p)}`, ok: res(ats.result), push: ats.result === "P" },
    ou && { k: "Total", v: `${ou.label} ${pct(ou.p)}`, ok: res(ou.result), push: ou.result === "P" },
    best ? { k: "Best bet", v: `${best.label} ${odds(best.odds)}`, ok: res(best.result), push: best.result === "P" }
      : { k: "Best bet", v: "none", ok: null },
  ].filter(Boolean);
}

function Mark({ ok, push, played }) {
  if (!played) return null;
  if (push) return <span className="dim">push</span>;
  if (ok == null) return <span className="dim">–</span>;
  return <span className={ok ? "pos" : "neg"}>{ok ? "✓" : "✗"}</span>;
}

function GameCard({ x, on, onClick }) {
  const a = x.actual;
  return (
    <button type="button" className={`sim-card${on ? " on" : ""}`} onClick={onClick}>
      <div className="sim-card-head"><b>{x.away} @ {x.home}</b><span className="dim">{dateLabel(x.date)}</span></div>
      <WinBar g={x} />
      {a ? <div className="sim-card-final">Final <b>{x.away} {a.away} – {a.home} {x.home}</b></div>
        : <div className="dim">proj {x.away} {x.score.away.m} – {x.score.home.m} {x.home}</div>}
      <div className="sim-card-picks">
        {callsOf(x).map(c => (
          <div key={c.k} className="pick">
            <small>{c.k}</small><span>{c.v}</span><Mark ok={c.ok} push={c.push} played={!!a} />
          </div>
        ))}
      </div>
    </button>
  );
}

/** A finished game: each of the sim's calls, why, and how it went. */
function CallsBox({ g }) {
  const m = g.market || {};
  const why = {
    Winner: `the sim gave ${g.win.home >= g.win.away ? g.home : g.away} the better chance to win`,
    Spread: m.spread != null ? `sim line ${teamBy(g, g.score.margin.m)} vs market ${favLine(g, m.spread)}: the side the sim gave the better cover chance` : "",
    Total: m.total != null ? `sim total ${g.score.total.m} vs market ${m.total}` : "",
    "Best bet": "the bet with the biggest edge at its price (it can disagree with the winner pick when an underdog's price is long enough)",
  };
  return (
    <section className="panelbox">
      <div className="sec-title">THE SIM'S CALLS · FINAL {g.away} {g.actual.away} – {g.actual.home} {g.home}</div>
      <table className="bets calls">
        <tbody>
          {callsOf(g).map(c => (
            <tr key={c.k}>
              <td className="l"><b>{c.k}</b></td><td className="l">{c.v}</td>
              <td><Mark ok={c.ok} push={c.push} played /></td>
              <td className="l dim">{why[c.k]}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

function WinBar({ g, big }) {
  const a = g.win.away + g.win.tie / 2, h = g.win.home + g.win.tie / 2;
  return (
    <div className={`winbar${big ? " big" : ""}`} title={`${g.away} ${pct(a)} · ${g.home} ${pct(h)}${g.win.tie ? ` (ties ${pct(g.win.tie)} split)` : ""}`}>
      <span className={`wa${a >= h ? " fav" : ""}`} style={{ width: `${a * 100}%` }}>{g.away} {pct(a)}</span>
      <span className={`wh${h > a ? " fav" : ""}`} style={{ width: `${h * 100}%` }}>{pct(h)} {g.home}</span>
    </div>
  );
}

/** Three-way split: left side wins / push / right side wins. */
function Outcome({ left, push, right }) {
  return (
    <div className="outcome">
      <span className="o-l" style={{ width: `${left.p * 100}%` }} title={`${left.label} ${pct1(left.p)}`}>{left.label} {pct(left.p)}</span>
      {push > 0.004 && <span className="o-p" style={{ width: `${push * 100}%` }} title={`push ${pct1(push)}`}>{push >= 0.05 ? `push ${pct(push)}` : ""}</span>}
      <span className="o-r" style={{ width: `${right.p * 100}%` }} title={`${right.label} ${pct1(right.p)}`}>{pct(right.p)} {right.label}</span>
    </div>
  );
}

function GameDetail({ g, record }) {
  const m = g.market || {};
  const bets = m.bets || [];
  const by = (t, s) => bets.find(b => b.type === t && b.side === s);
  const best = m.best;
  const a = g.actual;
  return (
    <div className="sim-detail">
      <section className="panelbox">
        <div className="sim-title">
          <b>{g.away} @ {g.home}</b>
          <span className="dim">{dateLabel(g.date)}{g.time ? ` · ${g.time}` : ""}</span>
          {a && <span className="sim-final">FINAL {g.away} {a.away} – {a.home} {g.home}</span>}
        </div>
        <WinBar g={g} big />
        <div className="sim-kpis">
          <Kpi label="Projected score" v={`${g.away} ${g.score.away.m} – ${g.score.home.m} ${g.home}`}
            sub={`average of ${g.sims.toLocaleString()} sims`} />
          <Kpi label="Sim line" v={teamBy(g, g.score.margin.m)} sub={`market ${favLine(g, m.spread)}`} />
          <Kpi label="Sim total" v={g.score.total.m} sub={m.total != null ? `market ${m.total}` : "no market total"} />
          {m.win_home != null && (
            <Kpi label={`${g.home} to win`} v={`sim ${pct(g.win.home + g.win.tie / 2)}`} sub={`market ${pct(m.win_home)}`} />
          )}
        </div>
        {m.spread != null && by("spread", "home") && (
          <div className="sim-split">
            <small>SPREAD</small>
            <Outcome left={by("spread", "away")} push={m.push || 0} right={by("spread", "home")} />
          </div>
        )}
        {m.total != null && by("total", "over") && (
          <div className="sim-split">
            <small>TOTAL</small>
            <Outcome left={by("total", "under")} push={1 - m.over - m.under} right={by("total", "over")} />
          </div>
        )}
        <div className="sim-meta dim">
          QBs: {g.away} {g.qb[g.away]} · {g.home} {g.qb[g.home]}
          {[g.away, g.home].map(t => (g.out?.[t]?.length ? <span key={t}> · <span className="neg">{t} out:</span> {g.out[t].join(", ")}</span> : null))}
        </div>
      </section>

      {a && <CallsBox g={g} />}
      {bets.length > 0 && <BetBox g={g} bets={bets} best={best} record={record} />}

      <section className="sim-charts">
        <div className="panelbox">
          <div className="sec-title">MARGIN ({g.home} minus {g.away})</div>
          <Hist counts={g.margin_hist} lo={-40} mark={m.spread != null ? m.spread : null} actual={a ? a.home - a.away : null}
            markLabel={m.spread != null ? `market ${favLine(g, m.spread)}` : null}
            fmt={x => (x > 0 ? `${g.home} by ${x}` : x < 0 ? `${g.away} by ${-x}` : "tie")} n={g.sims}
            ticks={[-28, -14, 0, 14, 28]} tickFmt={x => (x > 0 ? `${g.home} +${x}` : x < 0 ? `${g.away} +${-x}` : "0")} />
        </div>
        <div className="panelbox">
          <div className="sec-title">TOTAL POINTS</div>
          <Hist counts={g.total_hist} lo={0} mark={m.total ?? null} actual={a ? a.home + a.away : null}
            markLabel={m.total != null ? `market ${m.total}` : null}
            fmt={x => `${x} points`} n={g.sims} clip={[10, 85]} ticks={[20, 30, 40, 50, 60, 70, 80]} />
        </div>
      </section>
      <div className="sim-tops dim">Most likely exact finals:{" "}
        {g.top_scores.map(s => <span key={`${s.home}-${s.away}`} className="chip">{g.away} {s.away}–{s.home} {g.home} <small>{(s.p * 100).toFixed(1)}%</small></span>)}
      </div>

      {g.team && <TeamStats g={g} />}
      {g.actual_box && <ActualBox g={g} />}
      <Typical g={g} />
      <PlayerSims g={g} />
    </div>
  );
}

const TEAM_ROWS = [["Total yards", "yds"], ["Passing yards", "pyd"], ["Rushing yards", "ryd"], ["Pass attempts", "att"],
  ["Completions", "cmp"], ["Carries", "car"], ["Passing TDs", "ptd"], ["Rushing TDs", "rtd"], ["Interceptions thrown", "int"],
  ["Sacks taken", "sacks"], ["Fumbles lost", "fum"]];

/** Team stat lines: the sims' average for each side, and the real one for past games. */
function TeamStats({ g }) {
  const act = g.actual_team;
  const fmt = v => (v == null ? "—" : Number.isInteger(v) ? v : v.toFixed(v < 10 ? 1 : 0));
  const teams = [g.away, g.home];
  return (
    <section className="panelbox">
      <div className="sec-title">TEAM STATS · sim average{act ? " vs actual" : ""}</div>
      <table className="bets teamstats">
        <thead>
          <tr><th className="l" />{teams.map(t => <th key={t} colSpan={act ? 2 : 1}>{t}</th>)}</tr>
          {act && <tr><th className="l" />{teams.map(t => [<th key={t + "s"} className="dim">sim</th>, <th key={t + "a"}>actual</th>])}</tr>}
        </thead>
        <tbody>
          <tr><td className="l">Points</td>{teams.map(t => {
            const home = t === g.home;
            return [<td key={t + "s"} className={act ? "dim" : ""}>{home ? g.score.home.m : g.score.away.m}</td>,
              act && <td key={t + "a"}><b>{g.actual[home ? "home" : "away"]}</b></td>];
          })}</tr>
          {TEAM_ROWS.filter(([, k]) => k in (g.team[g.home] || {}) || (act && k in (act[g.home] || {}))).map(([label, k]) => (
            <tr key={k}><td className="l">{label}</td>{teams.map(t => {
              const sim = g.team[t]?.[k];
              const real = act?.[t]?.[k];
              const diff = sim != null && real != null ? real - sim : null;
              const big = diff != null && Math.abs(diff) > Math.max(1.5, Math.abs(sim) * 0.25);
              return [<td key={t + "s"} className={act ? "dim" : ""}>{fmt(sim)}</td>,
                act && <td key={t + "a"} className={big ? (diff > 0 ? "hi" : "lo") : ""}>{fmt(real)}</td>];
            })}</tr>
          ))}
        </tbody>
      </table>
      {act && <p className="dim sim-note">An actual number is highlighted when it is more than a quarter off the sim average (green above, red below). Sacks and fumbles aren't counted per sim.</p>}
    </section>
  );
}

/** The real box score of a finished game: every skill player who touched the ball. */
function ActualBox({ g }) {
  return (
    <section className="panelbox">
      <div className="sec-title">ACTUAL BOX SCORE · FINAL {g.away} {g.actual.away} – {g.actual.home} {g.home}</div>
      <div className="box-cols">
        {[g.away, g.home].map(team => <BoxScore key={team} team={team} rows={g.actual_box[team] || []} />)}
      </div>
    </section>
  );
}

function BetBox({ g, bets, best, record }) {
  const rows = ["ml", "spread", "total"].map(t => bets.filter(b => b.type === t)).filter(r => r.length);
  const settled = bets.some(b => b.result);
  return (
    <section className="panelbox">
      <div className="sec-title">BETS · sim chance vs the price</div>
      {best && best.ev > 0 ? (
        <div className={`bestbet ${evTone(best.ev) || "y"}`}>
          <small>BEST BET</small>
          <b>{best.label} {odds(best.odds)}</b>
          <span>sim {pct1(best.p)}{best.push ? ` (+${pct1(best.push)} push)` : ""} · fair {best.fair} · edge {evText(best.ev)}</span>
          {best.result && <span className={best.result === "W" ? "pos" : best.result === "L" ? "neg" : "dim"}>
            {best.result === "W" ? `WON +${best.profit.toFixed(2)}u` : best.result === "L" ? "LOST −1u" : "PUSH"}</span>}
        </div>
      ) : (
        <div className="bestbet">
          <small>BEST BET</small><b>No bet</b><span>the sim doesn't beat the price on any side here</span>
        </div>
      )}
      <table className="bets">
        <thead><tr><th className="l">Bet</th><th>Price</th><th>Sim wins</th><th>Push</th><th>Fair odds</th><th>Edge</th>{settled && <th>Result</th>}</tr></thead>
        <tbody>
          {rows.flat().map(b => (
            <tr key={b.label} className={best && b.label === best.label ? "best" : ""}>
              <td className="l">{b.label}</td><td>{odds(b.odds)}</td><td>{pct1(b.p)}</td>
              <td className="dim">{b.push >= 0.0005 ? pct1(b.push) : ""}</td><td>{b.fair ?? "—"}</td>
              <td className={`ev ${evTone(b.ev)}`}>{evText(b.ev)}</td>
              {settled && <td className={b.result === "W" ? "pos" : b.result === "L" ? "neg" : "dim"}>{b.result || ""}</td>}
            </tr>
          ))}
        </tbody>
      </table>
      <p className="dim sim-note">
        Edge = what 1 unit returns on average at that price if the sim's chances are right (a push gives the stake back).
        Green: edge of +3% or more. Red: −3% or worse.
        {record ? <> On the 2025–26 backtest, taking the best bet whenever its edge was positive went{" "}
          <b>{record.w}-{record.l}{record.p ? `-${record.p}` : ""}</b> ({record.units >= 0 ? "+" : ""}{record.units}u, {(record.roi * 100).toFixed(1)}% ROI) at closing prices.</> : null}
      </p>
    </section>
  );
}

function Kpi({ label, v, sub, t }) {
  return (
    <div className={`kpi${t ? ` t-${t}` : ""}`}>
      <small>{label}</small>
      <b>{v}</b>
      {sub && <span className="dim">{sub}</span>}
    </div>
  );
}

/** Single-series histogram: gold bars, a dashed marker at the market number
 *  (and a solid one at the real result, for past games); hover any bar. */
function Hist({ counts, lo, mark, markLabel, actual, fmt, n, clip, ticks, tickFmt }) {
  const [hover, setHover] = useState(null);
  let xs = counts.map((c, i) => ({ x: lo + i, c }));
  if (clip) xs = xs.filter(d => d.x >= clip[0] && d.x <= clip[1]);
  const W = 520, H = 150, pad = 18, bw = (W - 2) / xs.length;
  const max = Math.max(...xs.map(d => d.c), 1);
  const X = x => (x - xs[0].x) * bw + 1;
  const inView = v => v != null && v >= xs[0].x && v <= xs.at(-1).x;
  return (
    <div className="hist">
      <svg viewBox={`0 0 ${W} ${H + pad}`} className="chart" role="img" aria-label={markLabel || "distribution"}>
        {xs.map(d => {
          const h = (d.c / max) * (H - 8);
          return (
            <g key={d.x} onMouseEnter={() => setHover(d)} onMouseLeave={() => setHover(null)}>
              <rect x={X(d.x)} y={0} width={bw} height={H} fill="transparent" />
              <rect className="bar" x={X(d.x) + 0.5} y={H - h} width={Math.max(bw - 1, 1)} height={h} rx={1.5}
                fill={hover === d ? "var(--accent)" : "rgba(200,170,110,.55)"} />
            </g>
          );
        })}
        {inView(mark) && <line className="lineMark" x1={X(mark) + bw / 2} x2={X(mark) + bw / 2} y1={0} y2={H} strokeWidth={2} />}
        {inView(actual) && <line className="actMark" x1={X(actual) + bw / 2} x2={X(actual) + bw / 2} y1={0} y2={H} strokeWidth={2.5} />}
        {ticks.filter(t => t >= xs[0].x && t <= xs.at(-1).x).map(t => (
          <text key={t} x={X(t) + bw / 2} y={H + 14} textAnchor="middle">{tickFmt ? tickFmt(t) : t}</text>
        ))}
      </svg>
      <div className="hist-tip dim">
        {hover ? <><b>{fmt(hover.x)}</b>: {(hover.c / n * 100).toFixed(1)}% of sims</>
          : <>{markLabel ? <>dashed: {markLabel}</> : null}{actual != null ? <> · <span className="act-key">solid: actual {fmt(actual)}</span></> : null}</>}
      </div>
    </div>
  );
}

function Typical({ g }) {
  const t = g.typical;
  const [drives, setDrives] = useState(false);
  const qs = Math.max(t.quarters[g.home].length, t.quarters[g.away].length, 4);
  return (
    <section className="panelbox">
      <div className="sec-title">THE TYPICAL GAME · sim #{t.sim.toLocaleString()} of {g.sims.toLocaleString()}</div>
      <p className="dim sim-note">The one sim, of the {g.win.home >= g.win.away ? g.home : g.away} wins, whose final score and key players sit closest to the middle of all {g.sims.toLocaleString()} sims: a realistic game story, not a forecast of the exact score.</p>
      <table className="linescore">
        <thead><tr><th />{Array.from({ length: qs }, (_, i) => <th key={i}>{i < 4 ? `Q${i + 1}` : "OT"}</th>)}<th>T</th></tr></thead>
        <tbody>
          {[g.away, g.home].map(team => (
            <tr key={team} className={t[team === g.home ? "home" : "away"] > t[team === g.home ? "away" : "home"] ? "won" : ""}>
              <td className="l"><b>{team}</b></td>
              {Array.from({ length: qs }, (_, i) => <td key={i}>{t.quarters[team][i] ?? 0}</td>)}
              <td><b>{team === g.home ? t.home : t.away}</b></td>
            </tr>
          ))}
        </tbody>
      </table>
      <ol className="scoring">
        {t.scores.map((s, i) => (
          <li key={i}>
            <span className="slot">{s.q > 4 ? "OT" : `Q${s.q}`} {s.clock}</span>
            <b className="team">{s.team}</b>
            <span>{s.text}</span>
            <span className="score dim">{g.away} {s.away}–{s.home} {g.home}</span>
          </li>
        ))}
      </ol>
      <button type="button" className="linkbtn" onClick={() => setDrives(x => !x)}>{drives ? "Hide" : "Show"} drive chart ({t.drives.length} drives)</button>
      {drives && (
        <table className="drives">
          <thead><tr><th>Team</th><th>Qtr</th><th>Start</th><th>Field</th><th>Plays</th><th>Yds</th><th>Time</th><th className="l">Result</th></tr></thead>
          <tbody>
            {t.drives.map((d, i) => (
              <tr key={i} className={/Touchdown|Field goal/.test(d.result) && !/returned/.test(d.result) ? "scored" : ""}>
                <td><b>{d.team}</b></td><td>{d.q > 4 ? "OT" : d.q}</td><td>{d.clock}</td><td>{d.start}</td>
                <td>{d.plays}</td><td>{d.yards}</td>
                <td>{d.secs == null ? "" : `${Math.floor(d.secs / 60)}:${String(d.secs % 60).padStart(2, "0")}`}</td>
                <td className="l">{d.result}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="box-cols">
        {[g.away, g.home].map(team => <BoxScore key={team} team={team} rows={t.box[team] || []} />)}
      </div>
    </section>
  );
}

function BoxScore({ team, rows }) {
  const pass = rows.filter(r => r.att > 0);
  const rush = rows.filter(r => r.car > 0).sort((a, b) => b.ryd - a.ryd);
  const recv = rows.filter(r => r.tgt > 0).sort((a, b) => b.reyd - a.reyd);
  return (
    <div className="box">
      <div className="grp">{team}</div>
      <table className="boxtbl">
        <tbody>
          <tr className="h"><td className="l">Passing</td><td>C/ATT</td><td>YDS</td><td>TD</td><td>INT</td></tr>
          {pass.map(r => <tr key={r.pid}><td className="l">{r.n}</td><td>{r.cmp}/{r.att}</td><td>{r.pyd}</td><td>{r.ptd}</td><td>{r.int}</td></tr>)}
          <tr className="h"><td className="l">Rushing</td><td>CAR</td><td>YDS</td><td>TD</td><td /></tr>
          {rush.map(r => <tr key={r.pid}><td className="l">{r.n}</td><td>{r.car}</td><td>{r.ryd}</td><td>{r.rtd}</td><td /></tr>)}
          <tr className="h"><td className="l">Receiving</td><td>REC/TGT</td><td>YDS</td><td>TD</td><td /></tr>
          {recv.map(r => <tr key={r.pid}><td className="l">{r.n}</td><td>{r.rec}/{r.tgt}</td><td>{r.reyd}</td><td>{r.retd}</td><td /></tr>)}
        </tbody>
      </table>
    </div>
  );
}

function PlayerSims({ g }) {
  const [team, setTeam] = useState(g.away);
  const rows = g.players.filter(p => p.t === team);
  const past = !!g.actual;
  return (
    <section className="panelbox">
      <div className="sec-title sim-ps-head">
        <span>PLAYER SIMS · projection (10th–90th percentile){past ? " → actual" : ""}</span>
        <span className="seg">
          {[g.away, g.home].map(t => <button key={t} type="button" className={team === t ? "on" : ""} onClick={() => setTeam(t)}>{t}</button>)}
        </span>
      </div>
      <table className="psims">
        <thead><tr><th className="l">Player</th><th>Stat lines</th><th>TD</th>{!past && <th className="l">Props: sim P(over) · fair odds · edge</th>}</tr></thead>
        <tbody>
          {rows.map(p => (
            <tr key={p.pid} className={past && !p.act ? "dnp" : ""}>
              <td className="l"><b>{p.n}</b> <span className="dim">{p.p}</span>{past && !p.act && <span className="dim"> · did not play</span>}</td>
              <td className="l">
                {Object.entries(p.s).map(([c, s]) => {
                  const y = p.act?.[c];
                  const inside = y != null && y >= s.q[0] && y <= s.q[4];
                  return (
                    <span key={c} className="stat" title={`${CAT[c] || c}: average ${s.m}, median ${s.q[2]}, middle half ${s.q[1]}–${s.q[3]}`}>
                      <small>{CAT[c] || c}</small> <b>{s.proj ?? s.m}</b> <span className="dim">({Math.round(s.q[0])}–{Math.round(s.q[4])})</span>
                      {y != null && <> <span className={`act ${inside ? "in" : "out"}`}>→ {y}</span></>}
                    </span>
                  );
                })}
              </td>
              <td className="tdp">{pct(p.td)}{p.act && <span className={p.act.td ? "pos" : "dim"}> {p.act.td ? "✓ TD" : ""}</span>}</td>
              {!past && (
                <td className="l">
                  {p.props.some(o => o.main) ? p.props.filter(o => o.main).map(o => {
                    const ev = o.best_o != null ? o.over * decimal(o.best_o) - 1 : null;
                    return (
                      <span key={`${o.cat}${o.line}`} className={`propchip ${evTone(ev)}`}
                        title={`sim median ${o.med}${o.best_o ? ` · best over price ${odds(o.best_o)}` : " · no over price"}`}>
                        {CAT[o.cat] || o.cat} o{o.line}: <b>{pct(o.over)}</b> <small>{(1 / Math.max(o.over, 0.01)).toFixed(2)}{ev != null ? ` · ${evText(ev)}` : ""}</small>
                      </span>
                    );
                  }) : <span className="dim">—</span>}
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
      {past && <p className="dim sim-note">→ actual: gold when it landed inside the sim's 10th–90th range (should be about 8 in 10), red when outside.</p>}
    </section>
  );
}

function PastResults() {
  const [past, err] = useJson("/nfl_past.json");
  // "season" shows the season record; a number shows that week's games
  const [week, setWeek] = useState(null);
  const [sel, setSel] = useState(null);
  if (err) return <p className="dim sim-empty">No past sims yet. Run <code>python -m nflsim.past</code> from nfl/.</p>;
  if (!past) return <p className="dim sim-empty">Loading past sims…</p>;
  const wk = week ?? past.weeks[0]?.week;            // newest finished week first
  const games = wk === "season" ? [] : (past.weeks.find(w => w.week === wk)?.games || []);
  const g = games.find(x => x.game_id === sel) || games[0];
  const rec = past.summary?.by_week?.find(w => w.week === wk);
  const record = past.backtest?.all_ev0;
  const pick = w => { setWeek(w); setSel(null); };
  return (
    <>
      <div className="sim-weekpick">
        <span className="dim">Week</span>
        <span className="seg">
          {[...past.weeks].reverse().map(w => (
            <button key={w.week} type="button" className={wk === w.week ? "on" : ""} onClick={() => pick(w.week)}>{w.week}</button>
          ))}
          <button type="button" className={wk === "season" ? "on" : ""} onClick={() => pick("season")}>SEASON</button>
        </span>
        {rec && <span className="dim">week {wk}: winners <b>{rec.su}</b> · spread <b>{rec.ats}</b> · total <b>{rec.ou}</b></span>}
        <span className="dim sim-weeknote">{past.meta.sims.toLocaleString()} sims per game, using only what was known before kickoff</span>
      </div>
      {wk === "season" ? (
        <div className="sim-body"><PastSummary past={past} /></div>
      ) : (
        <div className="sim-body">
          <nav className="sim-list">
            {games.map(x => <GameCard key={x.game_id} x={x} on={x === g} onClick={() => setSel(x.game_id)} />)}
          </nav>
          {g && <GameDetail key={g.game_id} g={g} record={record} />}
        </div>
      )}
    </>
  );
}

function Record({ label, r }) {
  if (!r) return null;
  return (
    <tr>
      <td className="l">{label}</td>
      <td>{r.w}-{r.l}{r.p ? `-${r.p}` : ""}</td>
      <td className={r.units >= 0 ? "pos" : "neg"}>{r.units >= 0 ? "+" : ""}{r.units}u</td>
      <td>{r.roi != null ? `${(r.roi * 100).toFixed(1)}%` : r.n ? `${((r.units / r.n) * 100).toFixed(1)}%` : ""}</td>
    </tr>
  );
}

function PastSummary({ past }) {
  const s = past.summary, bt = past.backtest;
  if (!s) return <div className="sim-detail"><p className="dim">No finished games yet.</p></div>;
  return (
    <div className="sim-detail">
      <section className="panelbox">
        <div className="sec-title">{past.meta.season} SO FAR · {s.games} GAMES</div>
        <div className="sim-kpis">
          <Kpi label="Picked the winner" v={s.straight_up} />
          <Kpi label="Margin miss (avg)" v={`${s.margin_mae} pts`} sub={`market spread ${s.market_margin_mae}`} />
          <Kpi label="Total miss (avg)" v={`${s.total_mae} pts`} sub={`market total ${s.market_total_mae}`} />
        </div>
        {s.records && <Records r={s.records} weeks={s.by_week} />}
        <table className="bets">
          <thead><tr><th className="l">Best bet each game (edge &gt; 0)</th><th>Record</th><th>Units</th><th>ROI</th></tr></thead>
          <tbody>
            <Record label="All" r={s.best_bets.all} />
            <Record label="Moneyline" r={s.best_bets.ml} />
            <Record label="Spread" r={s.best_bets.spread} />
            <Record label="Total" r={s.best_bets.total} />
          </tbody>
        </table>
        <div className="sec-title" style={{ marginTop: 12 }}>PLAYER STATS INSIDE THE SIM'S 10TH–90TH RANGE (target ~80%)</div>
        <div className="sim-tops">
          {Object.entries(s.players_in_80).map(([c, v]) => <span key={c} className="chip">{CAT[c] || c} <b>{pct(v)}</b></span>)}
        </div>
      </section>
      {bt && (
        <section className="panelbox">
          <div className="sec-title">THE SAME BEST-BET RULE OVER THE FULL BACKTEST ({bt.seasons.join("–")}, closing prices)</div>
          <table className="bets">
            <thead><tr><th className="l">Bets taken</th><th>Record</th><th>Units</th><th>ROI</th></tr></thead>
            <tbody>
              <Record label="All, edge > 0" r={bt.all_ev0} />
              <Record label="All, edge > 5%" r={bt.all_ev5} />
              <Record label="Moneyline, edge > 0" r={bt.ml_ev0} />
              <Record label="Spread, edge > 0" r={bt.spread_ev0} />
              <Record label="Total, edge > 0" r={bt.total_ev0} />
            </tbody>
          </table>
          <p className="dim sim-note">At standard −110 prices a spread or total bettor needs to win 52.4% to break even. Treat a record near even as "the sim is about as good as the market", not as an edge.</p>
        </section>
      )}
      <p className="dim sim-note">Pick a game on the left to see its sims next to what actually happened.</p>
    </div>
  );
}

const wl = r => `${r.w}-${r.l}${r.p ? `-${r.p}` : ""}`;
const rate = r => (r.w + r.l ? `${Math.round((r.w / (r.w + r.l)) * 100)}%` : "");

function Records({ r, weeks }) {
  return (
    <>
      <table className="bets records">
        <thead><tr><th className="l">The sim's picks</th><th>Record</th><th>Hit rate</th><th className="l">What counts</th></tr></thead>
        <tbody>
          <tr><td className="l">Winners</td><td>{r.su.w}-{r.su.l}{r.su.ties ? ` (${r.su.ties} tie)` : ""}</td><td>{rate(r.su)}</td><td className="l dim">team the sim gave the higher win chance</td></tr>
          <tr><td className="l">Winners, sim 60%+</td><td>{wl(r.su_60)}</td><td>{rate(r.su_60)}</td><td className="l dim">only games it was confident about</td></tr>
          <tr><td className="l">Winners, sim 70%+</td><td>{wl(r.su_70)}</td><td>{rate(r.su_70)}</td><td className="l dim" /></tr>
          <tr><td className="l">Against the spread</td><td>{wl(r.ats)}</td><td>{rate(r.ats)}</td><td className="l dim">side the sim gave the better cover chance, at the closing line (pushes last)</td></tr>
          <tr><td className="l">Against the spread, sim 55%+</td><td>{wl(r.ats_55)}</td><td>{rate(r.ats_55)}</td><td className="l dim" /></tr>
          <tr><td className="l">Over / under</td><td>{wl(r.ou)}</td><td>{rate(r.ou)}</td><td className="l dim">side of the closing total the sim favoured</td></tr>
          <tr><td className="l">Over / under, sim 55%+</td><td>{wl(r.ou_55)}</td><td>{rate(r.ou_55)}</td><td className="l dim" /></tr>
        </tbody>
      </table>
      <table className="bets records">
        <thead><tr><th className="l">Week</th><th>Winners</th><th>Spread</th><th>Total</th></tr></thead>
        <tbody>{weeks.map(w => <tr key={w.week}><td className="l">Week {w.week}</td><td>{w.su}</td><td>{w.ats}</td><td>{w.ou}</td></tr>)}</tbody>
      </table>
      <p className="dim sim-note">A spread or total pick needs 52.4% to beat standard -110 juice.</p>
    </>
  );
}
