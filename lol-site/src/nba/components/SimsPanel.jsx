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
      <div className="sim-sub dim">week {sims.meta.week} · {sims.meta.sims.toLocaleString()} sims per game, anchored to the market spread and total · updated {sims.meta.generated}</div>
      <div className="sim-body">
        <nav className="sim-list">
          {games.map(x => <GameCard key={x.id} x={x} on={x === g} onClick={() => setSel(x.id)} />)}
        </nav>
        {g && <GameDetail key={g.id} g={g} />}
      </div>
    </>
  );
}

function Mark({ r }) {
  if (!r) return null;
  if (r === "P") return <span className="dim">PUSH</span>;
  return <span className={r === "W" ? "pos" : "neg"}>{r === "W" ? "WIN" : "LOSS"}</span>;
}

const projText = g => (g.proj ? `${g.away} ${g.proj.away} – ${g.proj.home} ${g.home}` : `${g.away} ${g.score.away.m} – ${g.score.home.m} ${g.home}`);

function GameCard({ x, on, onClick }) {
  const a = x.actual;
  const sp = x.pick?.spread, ml = x.pick?.ml;
  return (
    <button type="button" className={`sim-card${on ? " on" : ""}`} onClick={onClick}>
      <div className="sim-card-head"><b>{x.away} @ {x.home}</b><span className="dim">{dateLabel(x.date)}</span></div>
      <div className="sim-card-picks">
        <div className="pick"><small>Pick</small><span><b>{sp ? sp.label : "no line"}</b>{sp ? <span className="dim"> · edge {sp.edge}</span> : null}</span><Mark r={sp?.result} /></div>
        {ml && <div className="pick"><small>ML lean</small><span>{ml.label} {odds(ml.odds)}</span><Mark r={ml.result} /></div>}
        <div className="pick"><small>Projected</small><span className="dim">{projText(x)}</span></div>
        {a && <div className="pick"><small>Final</small><span>{x.away} {a.away} – {a.home} {x.home}</span></div>}
      </div>
    </button>
  );
}

/** The spread pick: the side of the market line the projected margin favours. */
function PickBox({ g, rule }) {
  const m = g.market || {};
  const sp = g.pick?.spread, ml = g.pick?.ml;
  const a = g.actual;
  return (
    <section className="panelbox">
      <div className="sec-title">THE PICK</div>
      {sp ? (
        <div className={`bestbet ${sp.result === "W" ? "g" : sp.result === "L" ? "r" : "y"}`}>
          <small>SPREAD</small>
          <b>{sp.label}</b>
          <span>projected {teamBy(g, g.proj.margin)} vs market {favLine(g, m.spread)} · edge {sp.edge} pts</span>
          {a && <Mark r={sp.result} />}
        </div>
      ) : <div className="bestbet"><small>SPREAD</small><b>No pick</b><span>no market line yet</span></div>}
      <div className="bestbet">
        <small>MONEYLINE</small>
        {ml ? <><b>{ml.label} {odds(ml.odds)}</b><span>lean only: the pick is a small underdog (+3 or less)</span>{a && <Mark r={ml.result} />}</>
          : <><b>No bet</b><span>moneylines only as a lean on a +0.5 to +3 underdog pick</span></>}
      </div>
      <p className="dim sim-note">
        Pick = whichever side of the closing spread the projected margin is on (projected {teamBy(g, g.proj?.margin ?? 0)};
        market {favLine(g, m.spread)}). The projection is an opponent-adjusted EPA rating model (passing, rushing, points,
        starting QB, rest) pulled {Math.round((1 - (rule?.shrink ?? 0.6)) * 100)}% toward a close game, so about 9 in 10 picks
        are underdogs. 2019–25 it won 51.6% at closing lines, and bigger edges did not win more often than small ones.
        Win odds, score ranges and player numbers below come from the {g.sims.toLocaleString()} snap-by-snap sims, anchored to
        the market spread and total so each team's volume follows a realistic game script.
      </p>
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

function GameDetail({ g, rule }) {
  const m = g.market || {};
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
          <Kpi label="Projected score" v={projText(g)} sub={g.proj ? "rating model margin, sim total" : `average of ${g.sims.toLocaleString()} sims`} />
          <Kpi label="Projected margin" v={g.proj ? teamBy(g, g.proj.margin) : teamBy(g, g.score.margin.m)} sub={`market ${favLine(g, m.spread)}`} />
          {m.win_home != null && (
            <Kpi label={`${g.home} to win`} v={`sim ${pct(g.win.home + g.win.tie / 2)}`} sub={`market ${pct(m.win_home)}`} />
          )}
        </div>
        <div className="sim-meta dim">
          QBs: {g.away} {g.qb[g.away]} · {g.home} {g.qb[g.home]}
          {[g.away, g.home].map(t => (g.out?.[t]?.length ? <span key={t}> · <span className="neg">{t} out:</span> {g.out[t].join(", ")}</span> : null))}
        </div>
      </section>

      {g.pick && <PickBox g={g} rule={rule} />}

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
  const rec = past.picks?.by_week?.find(w => w.week === wk);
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
        {rec && <span className="dim">week {wk} spread picks: <b>{wl(rec)}</b> ({rate(rec)})</span>}
        <span className="dim sim-weeknote">{past.meta.sims.toLocaleString()} sims per game, using only what was known before kickoff</span>
      </div>
      {wk === "season" ? (
        <div className="sim-body"><PastSummary past={past} /></div>
      ) : (
        <div className="sim-body">
          <nav className="sim-list">
            {games.map(x => <GameCard key={x.game_id} x={x} on={x === g} onClick={() => setSel(x.game_id)} />)}
          </nav>
          {g && <GameDetail key={g.game_id} g={g} rule={past.rule} />}
        </div>
      )}
    </>
  );
}

function PastSummary({ past }) {
  const pk = past.picks;
  if (!pk) return <div className="sim-detail"><p className="dim">No finished games yet.</p></div>;
  const lr = past.long_run || [];
  const tot = lr.reduce((t, x) => ({ w: t.w + x.spread.W, l: t.l + x.spread.L, p: t.p + x.spread.P }), { w: 0, l: 0, p: 0 });
  const mlTot = lr.reduce((t, x) => ({ w: t.w + x.ml.W, l: t.l + x.ml.L, units: t.units + x.ml.units }), { w: 0, l: 0, units: 0 });
  return (
    <div className="sim-detail">
      <section className="panelbox">
        <div className="sec-title">{past.meta.season} SPREAD PICKS · showing every pick · {wl(pk.spread)} · {rate1(pk.spread)}</div>
        <div className="sim-kpis">
          <Kpi label="Spread picks" v={wl(pk.spread)} sub={rate1(pk.spread)} />
          <Kpi label="ML leans" v={`${pk.ml.w}-${pk.ml.l}`} sub={`${pk.ml.units >= 0 ? "+" : ""}${pk.ml.units}u`} />
        </div>
        <table className="bets records">
          <thead><tr><th className="l">Edge (pts)</th><th>Record</th><th>Hit rate</th><th className="l">Week</th><th>Record</th><th>Hit rate</th></tr></thead>
          <tbody>
            {Array.from({ length: Math.max(pk.by_edge.length, pk.by_week.length) }, (_, i) => {
              const e = pk.by_edge[i], w = pk.by_week[i];
              return (
                <tr key={i}>
                  <td className="l">{e ? e.label : ""}</td><td>{e ? wl(e) : ""}</td><td>{e ? rate(e) : ""}</td>
                  <td className="l">{w ? `Week ${w.week}` : ""}</td><td>{w ? wl(w) : ""}</td><td>{w ? rate(w) : ""}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <table className="bets picklist">
          <thead><tr><th className="l">Date</th><th className="l">Game</th><th className="l">Pick</th><th>Edge</th><th>Projected</th><th>Final</th><th>Result</th><th className="l">ML lean</th></tr></thead>
          <tbody>
            {pk.list.map(r => (
              <tr key={`${r.date}${r.home}`}>
                <td className="l dim">{r.date}</td>
                <td className="l">{r.away} at {r.home}</td>
                <td className="l"><b>{r.pick}</b></td>
                <td>{r.edge}</td>
                <td className="dim">{r.proj_away}–{r.proj_home}</td>
                <td>{r.final_away}–{r.final_home}</td>
                <td><Mark r={r.result} /></td>
                <td className="l">{r.ml ? <>{r.ml} <Mark r={r.ml_result} /></> : <span className="dim">—</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      {lr.length > 0 && (
        <section className="panelbox">
          <div className="sec-title">THE SAME RULE IN EARLIER SEASONS (walk-forward, closing lines)</div>
          <table className="bets records">
            <thead><tr><th className="l">Season</th><th>Spread picks</th><th>Hit rate</th><th>ML leans</th><th>Units</th></tr></thead>
            <tbody>
              {lr.map(x => (
                <tr key={x.season}>
                  <td className="l">{x.season}</td>
                  <td>{x.spread.W}-{x.spread.L}{x.spread.P ? `-${x.spread.P}` : ""}</td>
                  <td>{rate1({ w: x.spread.W, l: x.spread.L })}</td>
                  <td>{x.ml.W}-{x.ml.L}</td>
                  <td className={x.ml.units >= 0 ? "pos" : "neg"}>{x.ml.units >= 0 ? "+" : ""}{x.ml.units}u</td>
                </tr>
              ))}
              <tr className="best">
                <td className="l"><b>All</b></td><td><b>{wl(tot)}</b></td><td><b>{rate1(tot)}</b></td>
                <td>{mlTot.w}-{mlTot.l}</td><td className={mlTot.units >= 0 ? "pos" : "neg"}>{mlTot.units >= 0 ? "+" : ""}{mlTot.units.toFixed(1)}u</td>
              </tr>
            </tbody>
          </table>
          <p className="dim sim-note">A spread bet at −110 needs 52.4% to make money. Long-run this rule wins a little over half its picks;
            single seasons swing from about 48% to 57%, so a hot stretch (like this one) is mostly the underdog run, not a sure thing.</p>
        </section>
      )}
      <p className="dim sim-note">Pick a week above to see each game's sims next to what actually happened.</p>
    </div>
  );
}

const wl = r => `${r.w}-${r.l}${r.p ? `-${r.p}` : ""}`;
const rate = r => (r.w + r.l ? `${Math.round((r.w / (r.w + r.l)) * 100)}%` : "");
const rate1 = r => (r.w + r.l ? `${((r.w / (r.w + r.l)) * 100).toFixed(1)}%` : "");
