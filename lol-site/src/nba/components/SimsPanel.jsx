import { Fragment, createContext, useContext, useEffect, useMemo, useState } from "react";
import { useDraggable } from "../lib/useDraggable";
import { dateLabel } from "../lib/format";
import { calcRow } from "../lib/board";

// Upcoming game sims (/<sport>_sims.json: python -m nflsim.run / nbasim.run)
// and this season's past results (/<sport>_past.json). Each file is fetched
// once, the first time it is needed. One panel serves both sports; the bits
// that differ (box scores, team stats, wording) switch on SportCtx.
const SportCtx = createContext("nfl");
const RUN = { nfl: "nfl/ → python -m nflsim", nba: "nba/ → python -m nbasim" };
const cache = {};
function useJson(url, enabled = true) {
  const [data, setData] = useState(cache[url] || null);
  const [err, setErr] = useState(null);
  useEffect(() => { setData(cache[url] || null); setErr(null); }, [url]);
  useEffect(() => {
    if (!enabled || !url || cache[url]) return;
    fetch(url, { cache: "no-store" })
      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then(j => (j && j.sealed ? unseal(j, getPw() || "") : j))
      .then(j => { cache[url] = j; setData(j); })
      .catch(setErr);
  }, [url, enabled]);
  return [data, err];
}

// The NBA sim files are sealed (AES-GCM, key from the password by PBKDF2 -
// see nba/nbasim/seal.py), so they're unreadable without it. Typing the
// password decrypts them here; it's remembered in this browser only. NFL files
// are plain.
const PW_KEY = "nba_sims_pw_v1";
const getPw = () => { try { return localStorage.getItem(PW_KEY); } catch { return null; } };
const b64 = s => Uint8Array.from(atob(s), c => c.charCodeAt(0));
async function unseal(obj, pw) {
  const base = await crypto.subtle.importKey("raw", new TextEncoder().encode(pw), "PBKDF2", false, ["deriveKey"]);
  const key = await crypto.subtle.deriveKey({ name: "PBKDF2", salt: b64(obj.salt), iterations: obj.iter, hash: "SHA-256" },
    base, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
  const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: b64(obj.iv) }, key, b64(obj.data));
  return JSON.parse(new TextDecoder().decode(plain));
}
export function useSimsUnlocked(sport = "nba") {
  const [ok, setOk] = useState(() => sport !== "nba" || !!getPw());
  useEffect(() => {
    const on = () => setOk(sport !== "nba" || !!getPw());
    window.addEventListener("sims-unlock", on);
    return () => window.removeEventListener("sims-unlock", on);
  }, [sport]);
  return ok;
}
function Lock() {
  const [v, setV] = useState("");
  const [bad, setBad] = useState(false);
  const [busy, setBusy] = useState(false);
  const submit = async e => {
    e.preventDefault();
    setBusy(true);
    try {
      const j = await (await fetch("/nba_sims.json", { cache: "no-store" })).json();
      if (j.sealed) await unseal(j, v);           // throws on a wrong password
      try { localStorage.setItem(PW_KEY, v); } catch { /* storage blocked */ }
      window.dispatchEvent(new Event("sims-unlock"));
    } catch { setBad(true); }
    setBusy(false);
  };
  return (
    <form className="sim-lock" onSubmit={submit}>
      <b>Under maintenance</b>
      <input type="password" value={v} placeholder="" onChange={e => { setV(e.target.value); setBad(false); }} />
      <button type="submit" className="barbtn" disabled={busy}>→</button>
      {bad && <span className="dim">Not available yet.</span>}
    </form>
  );
}

/** prop (pid, cat, line) -> simulated P(over), for the board's SIM % column. */
/** {pid: {min, plays}} from the sims: projected minutes and chance he plays (player page). */
export function useSimMinutes(enabled, sport = "nba") {
  const [sims] = useJson(`/${sport}_sims.json`, enabled);
  return useMemo(() => {
    if (!sims) return null;
    const idx = new Map();
    for (const g of sims.games || []) for (const p of g.players) if (p.min != null) idx.set(String(p.pid), { min: p.min, plays: p.plays ?? 1 });
    return idx;
  }, [sims]);
}

/** {game id: {win, market, score}} from the sims, for the player page's game card. */
export function useSimGames(enabled, sport = "nba") {
  const [sims] = useJson(`/${sport}_sims.json`, enabled);
  return useMemo(() => {
    if (!sims) return null;
    return new Map((sims.games || []).map(g => [g.id, { win: g.win, market: g.market, score: g.score }]));
  }, [sims]);
}

export function useSimIndex(enabled, sport = "nfl") {
  const [sims] = useJson(`/${sport}_sims.json`, enabled);
  return useMemo(() => {
    const idx = new Map();
    for (const g of sims?.games || []) {
      // keyed by game too, so a stale sims file never lends last week's numbers to this week's props
      for (const p of g.players) for (const o of p.props) idx.set(`${g.id}|${p.pid}|${o.cat}|${o.line}`, { over: o.over, med: o.med });
    }
    return idx;
  }, [sims]);
}

const pct = p => `${Math.round(p * 100)}%`;
const pct1 = p => `${(p * 100).toFixed(1)}%`;
const signed = x => (x > 0 ? `+${x}` : `${x}`);
// decimal odds (payout per 1 staked, incl. stake): -110 -> 1.91, +150 -> 2.50
const odds = o => (o == null || o === 0 ? "—" : (1 + (o > 0 ? o / 100 : 100 / -o)).toFixed(2));
const decimal = o => (o == null ? null : 1 + (o > 0 ? o / 100 : 100 / -o));
// Colour means value, not likelihood: green when the sim's chance beats the
// price by 3%+ of the stake, red when it trails it by 3%+, plain in between.
const evTone = ev => (ev == null ? "" : ev >= 0.03 ? "g" : ev <= -0.03 ? "r" : "");
const evText = ev => (ev == null ? "—" : `${ev >= 0 ? "+" : ""}${(ev * 100).toFixed(1)}%`);
const teamBy = (g, m) => (Math.abs(m) < 0.05 ? "even" : m > 0 ? `${g.home} by ${m.toFixed(1)}` : `${g.away} by ${(-m).toFixed(1)}`);
// nflverse spread: positive = home favoured by that many
const favLine = (g, sp) => (sp == null ? "no line" : sp === 0 ? "pick'em" : sp > 0 ? `${g.home} −${sp}` : `${g.away} −${-sp}`);

const CAT = { pyd: "Pass Yds", ptd: "Pass TD", cmp: "Cmp", att: "Att", int: "INT", ryd: "Rush Yds", car: "Car",
  rec: "Rec", tgt: "Tgt", reyd: "Rec Yds", rry: "Rush+Rec", pry: "Pass+Rush", td: "Anytime TD", rtd: "Rush TD", retd: "Rec TD",
  pts: "Pts", reb: "Reb", ast: "Ast", fg3m: "3PM", stl: "Stl", blk: "Blk", tov: "TO", pra: "PRA", pr: "P+R", pa: "P+A",
  ra: "R+A", stocks: "Stl+Blk", fgm: "FGM", fga: "FGA", fg3a: "3PA", ftm: "FTM" };

/** GAME SIMS (this week) or PAST SIMS (a finished week you pick), as a draggable popup. */
// the board's row renderer, for the Top Picks name popover (set by NbaBoard)
const BoardCtx = createContext(null);

export function SimsPanel({ mode = "week", sport = "nfl", onClose, board = null }) {
  const drag = useDraggable();
  const past = mode === "past", top = mode === "top";
  const title = top ? "TOP PICKS" : past ? "PAST SIMS" : "GAME SIMS";
  return (
    <SportCtx.Provider value={sport}>
    <BoardCtx.Provider value={board}>
    <aside className={`parlay modal simpop${past || top ? " pastpop" : ""}${top ? " toppop" : ""}`} ref={drag.ref} style={drag.style}
      role="dialog" aria-label={title}>
      <header onMouseDown={drag.onMouseDown}>
        <b>{title}</b>
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
      </header>
      <Gate>{top ? <Top20 /> : past ? <PastResults /> : <ThisWeek />}</Gate>
    </aside>
    </BoardCtx.Provider>
    </SportCtx.Provider>
  );
}

function Gate({ children }) {
  return useSimsUnlocked(useContext(SportCtx)) ? children : <Lock />;
}

function ThisWeek() {
  const sport = useContext(SportCtx);
  const [sims, err] = useJson(`/${sport}_sims.json`);
  const [sel, setSel] = useState(null);
  if (err) return <p className="dim sim-empty">No sims yet. Run <code>{RUN[sport]}.run</code>.</p>;
  if (!sims) return <p className="dim sim-empty">Loading sims…</p>;
  const games = sims.games;
  const g = games.find(x => x.id === sel) || games[0];
  return (
    <>
      <div className="sim-sub dim">{sport === "nba" ? `${dateLabel(sims.meta.date)} on` : `week ${sims.meta.week}`} · {sims.meta.sims.toLocaleString()} sims per game, anchored to the market spread and total · updated {sims.meta.generated}</div>
      {sims.daily_parlays && Object.keys(sims.daily_parlays).length > 0 && <SlateParlays slates={sims.daily_parlays} games={sims.games} bt={sims.meta.parlay_bt} />}
      {sims.slate_parlays && <SlateParlays slates={{ [`Week ${sims.meta.week}`]: sims.slate_parlays }} games={sims.games} bt={sims.meta.parlay_bt} />}
      <div className="sim-body">
        <nav className="sim-list">
          {games.map(x => <GameCard key={x.id} x={x} on={x === g} onClick={() => setSel(x.id)} />)}
        </nav>
        {g && <GameDetail key={g.id} g={g} bt={sims.meta.parlay_bt} />}
      </div>
    </>
  );
}

function Mark({ r }) {
  if (!r) return null;
  if (r === "P") return <span className="dim">PUSH</span>;
  if (r === "V") return <span className="dim">VOID</span>;
  return <span className={r === "W" ? "pos" : "neg"}>{r === "W" ? "WIN" : "LOSS"}</span>;
}

const projText = g => (g.proj ? `${g.away} ${g.proj.away} – ${g.proj.home} ${g.home}` : `${g.away} ${g.score.away.m} – ${g.score.home.m} ${g.home}`);

function GameCard({ x, on, onClick }) {
  const a = x.actual;
  const sp = x.pick?.spread;
  return (
    <button type="button" className={`sim-card${on ? " on" : ""}`} onClick={onClick}>
      <div className="sim-card-head"><b>{x.away} @ {x.home}</b><span className="dim">{dateLabel(x.date)}</span></div>
      <div className="sim-card-picks">
        <div className="pick"><small>Pick</small><span><b>{sp ? sp.label : "no line"}</b>{sp ? <span className="dim"> · edge {sp.edge}</span> : null}</span><Mark r={sp?.result} /></div>
        <div className="pick"><small>Projected</small><span className="dim">{projText(x)}</span></div>
        {cardParlay(x) && <div className="pick"><small>Parlay</small><span><b>{odds(cardParlay(x).odds)}</b><span className="dim"> · {pct(cardParlay(x).p)} to hit</span></span><Mark r={cardParlay(x).result} /></div>}
        {a && <div className="pick"><small>Final</small><span>{x.away} {a.away} – {a.home} {x.home}</span></div>}
      </div>
    </button>
  );
}

/** The spread pick: the side of the market line the projected margin favours. */
function PickBox({ g, rule }) {
  const sport = useContext(SportCtx);
  const m = g.market || {};
  const sp = g.pick?.spread;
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
      {sport === "nba" ? (
        <p className="dim sim-note">
          Pick = whichever side of the spread the projected margin is on (projected {teamBy(g, g.proj?.margin ?? 0)};
          market {favLine(g, m.spread)}). The projection rates every player by ridge regression on game margins and
          on-court plus-minus (with a box-score prior), adds up who is expected to play and for how long, and adds team
          form, rest and home court. Win odds, score ranges and player numbers come from {g.sims.toLocaleString()}
          possession-by-possession sims, anchored to the market spread and total.
        </p>
      ) : (
        <p className="dim sim-note">
          Pick = whichever side of the closing spread the projected margin is on (projected {teamBy(g, g.proj?.margin ?? 0)};
          market {favLine(g, m.spread)}). The projection is an opponent-adjusted EPA rating model (passing, rushing, points,
          starting QB, rest) pulled {Math.round((1 - (rule?.shrink ?? 0.6)) * 100)}% toward a close game, so about 9 in 10 picks
          are underdogs. 2019–25 it won 51.6% at closing lines, and bigger edges did not win more often than small ones.
          Win odds, score ranges and player numbers below come from the {g.sims.toLocaleString()} snap-by-snap sims, anchored to
          the market spread and total so each team's volume follows a realistic game script.
        </p>
      )}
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

function GameDetail({ g, rule, parlays, bt }) {
  const sport = useContext(SportCtx);
  const nba = sport === "nba";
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
          {g.qb ? <>QBs: {g.away} {g.qb[g.away]} · {g.home} {g.qb[g.home]}</> : null}
          {[g.away, g.home].map(t => (g.out?.[t]?.length ? <span key={t}> · <span className="neg">{t} out:</span> {g.out[t].join(", ")}</span> : null))}
        </div>
      </section>

      {g.pick && <PickBox g={g} rule={rule} />}
      {hasParlays(g.parlays || parlays) && <ParlayBox sets={g.parlays || parlays} value={g.value} bt={bt} />}

      <section className="sim-charts">
        <div className="panelbox">
          <div className="sec-title">MARGIN ({g.home} minus {g.away})</div>
          <Hist counts={g.margin_hist} lo={-40} mark={m.spread != null ? m.spread : null} actual={a ? a.home - a.away : null}
            markLabel={m.spread != null ? `market ${favLine(g, m.spread)}` : null}
            fmt={x => (x > 0 ? `${g.home} by ${x}` : x < 0 ? `${g.away} by ${-x}` : "tie")} n={g.sims}
            ticks={nba ? [-30, -15, 0, 15, 30] : [-28, -14, 0, 14, 28]} tickFmt={x => (x > 0 ? `${g.home} +${x}` : x < 0 ? `${g.away} +${-x}` : "0")} />
        </div>
        <div className="panelbox">
          <div className="sec-title">TOTAL POINTS</div>
          <Hist counts={g.total_hist} lo={g.total_lo ?? 0} mark={m.total ?? null} actual={a ? a.home + a.away : null}
            markLabel={m.total != null ? `market ${m.total}` : null}
            fmt={x => `${x} points`} n={g.sims} clip={nba ? [180, 280] : [10, 85]}
            ticks={nba ? [190, 210, 230, 250, 270] : [20, 30, 40, 50, 60, 70, 80]} />
        </div>
      </section>
      <div className="sim-tops dim">Most likely exact finals:{" "}
        {g.top_scores.map(s => <span key={`${s.home}-${s.away}`} className="chip">{g.away} {s.away}–{s.home} {g.home} <small>{(s.p * 100).toFixed(1)}%</small></span>)}
      </div>

      {g.team && <TeamStats g={g} />}
      {g.actual_box && <ActualBox g={g} />}
      {g.typical && <Typical g={g} />}
      <PlayerSims g={g} />
    </div>
  );
}

const NBA_TEAM_ROWS = [["Field goals made", "fgm"], ["Field goals attempted", "fga"], ["3-pointers made", "fg3m"],
  ["Rebounds", "reb"], ["Assists", "ast"], ["Turnovers", "tov"], ["Steals", "stl"], ["Blocks", "blk"]];
const TEAM_ROWS = [["Total yards", "yds"], ["Passing yards", "pyd"], ["Rushing yards", "ryd"], ["Pass attempts", "att"],
  ["Completions", "cmp"], ["Carries", "car"], ["Passing TDs", "ptd"], ["Rushing TDs", "rtd"], ["Interceptions thrown", "int"],
  ["Sacks taken", "sacks"], ["Fumbles lost", "fum"]];

/** Team stat lines: the sims' average for each side, and the real one for past games. */
function TeamStats({ g }) {
  const nba = useContext(SportCtx) === "nba";
  const ROWS = nba ? NBA_TEAM_ROWS : TEAM_ROWS;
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
          {ROWS.filter(([, k]) => k in (g.team[g.home] || {}) || (act && k in (act[g.home] || {}))).map(([label, k]) => (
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
      {act && <p className="dim sim-note">An actual number is highlighted when it is more than a quarter off the sim average (green above, red below).{nba ? "" : " Sacks and fumbles aren't counted per sim."}</p>}
    </section>
  );
}

/** The real box score of a finished game: every skill player who touched the ball. */
function ActualBox({ g }) {
  const Box = useContext(SportCtx) === "nba" ? NbaBox : BoxScore;
  return (
    <section className="panelbox">
      <div className="sec-title">ACTUAL BOX SCORE · FINAL {g.away} {g.actual.away} – {g.actual.home} {g.home}</div>
      <div className="box-cols">
        {[g.away, g.home].map(team => <Box key={team} team={team} rows={g.actual_box[team] || []} />)}
      </div>
    </section>
  );
}

/** Basketball box score: everyone who played, by minutes. */
function NbaBox({ team, rows }) {
  return (
    <div className="box">
      <div className="grp">{team}</div>
      <table className="boxtbl">
        <tbody>
          <tr className="h"><td className="l">Player</td><td>MIN</td><td>PTS</td><td>REB</td><td>AST</td><td>3PM</td><td>STL</td><td>BLK</td><td>TO</td></tr>
          {rows.map(r => (
            <tr key={r.pid}><td className="l">{r.n}</td><td>{r.min}</td><td>{r.pts}</td><td>{r.reb}</td><td>{r.ast}</td>
              <td>{r.fg3m}</td><td>{r.stl}</td><td>{r.blk}</td><td>{r.tov}</td></tr>
          ))}
        </tbody>
      </table>
    </div>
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
  const nba = useContext(SportCtx) === "nba";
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
        <thead><tr><th className="l">Player</th><th>Stat lines</th><th>{nba ? "MIN" : "TD"}</th>{!past && <th className="l">Props: sim P(over) · fair odds · edge</th>}</tr></thead>
        <tbody>
          {rows.map(p => (
            <tr key={p.pid} className={past && !p.act ? "dnp" : ""}>
              <td className="l"><b>{p.n}</b> <span className="dim">{p.p}</span>{past && !p.act && <span className="dim"> · did not play</span>}
                {p.plays != null && p.plays < 0.9 && (
                  <div className="dim plays-note" title="Lines assume he plays: a prop is void if he sits, so his numbers come only from the sims he played in">
                    plays in {Math.round(p.plays * 100)}% of sims
                  </div>
                )}
              </td>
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
              {nba ? <td className="tdp">{p.min}{p.act ? <span className="dim"> → {p.act.min}</span> : null}</td>
                : <td className="tdp">{pct(p.td)}{p.act && <span className={p.act.td ? "pos" : "dim"}> {p.act.td ? "✓ TD" : ""}</span>}</td>}
              {!past && (
                <td className="l">
                  {p.props.some(o => o.main) ? p.props.filter(o => o.main).map(o => {
                    // NBA P/R/A lines carry `p`: the sims blended with the price (what the backtest says to trust)
                    const pc = o.p ?? o.over;
                    const ev = o.best_o != null ? pc * decimal(o.best_o) - 1 : null;
                    return (
                      <span key={`${o.cat}${o.line}`} className={`propchip ${evTone(ev)}`}
                        title={`sims ${pct(o.over)}${o.p != null ? `, blended with the price ${pct(o.p)}` : ""} · sim median ${o.med}${o.best_o ? ` · best over price ${odds(o.best_o)}` : " · no over price"}`}>
                        {CAT[o.cat] || o.cat} o{o.line}: <b>{pct(pc)}</b> <small>{(1 / Math.max(pc, 0.01)).toFixed(2)}{ev != null ? ` · ${evText(ev)}` : ""}</small>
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
  const sport = useContext(SportCtx);
  const nba = sport === "nba";
  const [past, err] = useJson(`/${sport}_past.json`);
  const [plog] = useJson(`/${sport}_parlays.json`);
  // "season" shows the season record; otherwise a week's games
  const [week, setWeek] = useState(null);
  const [season, setSeason] = useState(null);
  const [sel, setSel] = useState(null);
  const seasons = past?.meta?.seasons?.filter(x => past.weeks.some(w => w.season === x)) || [];
  const curSeason = season ?? seasons.at(-1) ?? null;
  const shown = (past?.weeks || []).filter(w => !curSeason || !w.season || w.season === curSeason);
  const wk = week ?? shown[0]?.week;              // newest finished week first
  const wkObj = shown.find(w => w.week === wk);
  // big seasons ship a file per week, fetched when the week is opened
  const [wkData, wkErr] = useJson(wkObj?.file ? `/${wkObj.file}` : "", !!wkObj?.file && !wkObj?.games);
  if (err) return <p className="dim sim-empty">No past sims yet. Run <code>{RUN[sport]}.past</code>.</p>;
  if (!past) return <p className="dim sim-empty">Loading past sims…</p>;
  const games = wk === "season" ? [] : (wkObj?.games || wkData?.games || []);
  const g = games.find(x => x.game_id === sel) || games[0];
  const rec = (past.picks_by_season?.[curSeason] || past.picks)?.by_week?.find(w => w.week === wk)
    || (wkObj && wkObj.w != null ? wkObj : null);
  const pick = w => { setWeek(w); setSel(null); };
  return (
    <>
      <div className="sim-weekpick">
        {seasons.length > 1 && (
          <span className="seg">
            {seasons.map(x => (
              <button key={x} type="button" className={curSeason === x ? "on" : ""}
                onClick={() => { setSeason(x); setWeek(null); setSel(null); }}>{x}</button>
            ))}
          </span>
        )}
        <span className="dim">{nba ? "Week of" : "Week"}</span>
        <span className="seg weeks">
          {[...shown].reverse().map(w => (
            <button key={w.week} type="button" className={wk === w.week ? "on" : ""} onClick={() => pick(w.week)}>{nba ? dateLabel(w.week) : w.week}</button>
          ))}
          <button type="button" className={wk === "season" ? "on" : ""} onClick={() => pick("season")}>SEASON</button>
        </span>
        {rec && <span className="dim">{nba ? "this week's" : `week ${wk}`} spread picks: <b>{wl(rec)}</b> ({rate(rec)})</span>}
        <span className="dim sim-weeknote">{past.meta.sims.toLocaleString()} sims per game, using only what was known before {nba ? "tip-off" : "kickoff"}</span>
      </div>
      {wk === "season" ? (
        <div className="sim-body"><PastSummary past={past} season={curSeason} plog={plog} /></div>
      ) : wkObj?.file && !wkObj.games && !wkData ? (
        <p className="dim sim-empty">{wkErr ? "Couldn't load this week." : "Loading week…"}</p>
      ) : (
        <div className="sim-body">
          <nav className="sim-list">
            {games.map(x => <GameCard key={x.game_id} x={x} on={x === g} onClick={() => setSel(x.game_id)} />)}
          </nav>
          {g && <GameDetail key={g.game_id} g={g} rule={past.rule} parlays={loggedParlays(plog, g)} />}
        </div>
      )}
    </>
  );
}

function PastSummary({ past, season, plog }) {
  const nba = useContext(SportCtx) === "nba";
  const pk = (season && past.picks_by_season?.[season]) || past.picks;
  if (!pk) return <div className="sim-detail"><p className="dim">No finished games yet.</p></div>;
  const showParlays = plog && (!season || !past.meta.seasons || season === past.meta.seasons.at(-1));
  const lr = past.long_run || [];
  const tot = lr.reduce((t, x) => ({ w: t.w + x.spread.W, l: t.l + x.spread.L, p: t.p + x.spread.P }), { w: 0, l: 0, p: 0 });
  return (
    <div className="sim-detail">
      <section className="panelbox">
        <div className="sec-title">{season || past.meta.season} SPREAD PICKS · showing every pick · {wl(pk.spread)} · {rate1(pk.spread)}</div>
        <div className="sim-kpis">
          <Kpi label="Spread picks" v={wl(pk.spread)} sub={rate1(pk.spread)} />
        </div>
        <table className="bets records">
          <thead><tr><th className="l">Edge (pts)</th><th>Record</th><th>Hit rate</th><th className="l">Week</th><th>Record</th><th>Hit rate</th></tr></thead>
          <tbody>
            {Array.from({ length: Math.max(pk.by_edge.length, pk.by_week.length) }, (_, i) => {
              const e = pk.by_edge[i], w = pk.by_week[i];
              return (
                <tr key={i}>
                  <td className="l">{e ? e.label : ""}</td><td>{e ? wl(e) : ""}</td><td>{e ? rate(e) : ""}</td>
                  <td className="l">{w ? (nba ? `Week of ${dateLabel(w.week)}` : `Week ${w.week}`) : ""}</td><td>{w ? wl(w) : ""}</td><td>{w ? rate(w) : ""}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <table className="bets picklist">
          <thead><tr><th className="l">Date</th><th className="l">Game</th><th className="l">Pick</th><th>Edge</th><th>Projected</th><th>Final</th><th>Result</th></tr></thead>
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
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      {lr.length > 0 && (
        <section className="panelbox">
          <div className="sec-title">THE SAME RULE IN EARLIER SEASONS (walk-forward, closing lines)</div>
          <table className="bets records">
            <thead><tr><th className="l">Season</th><th>Spread picks</th><th>Hit rate</th></tr></thead>
            <tbody>
              {lr.map(x => (
                <tr key={x.season}>
                  <td className="l">{x.season}</td>
                  <td>{x.spread.W}-{x.spread.L}{x.spread.P ? `-${x.spread.P}` : ""}</td>
                  <td>{rate1({ w: x.spread.W, l: x.spread.L })}</td>
                </tr>
              ))}
              <tr className="best">
                <td className="l"><b>All</b></td><td><b>{wl(tot)}</b></td><td><b>{rate1(tot)}</b></td>
              </tr>
            </tbody>
          </table>
          <p className="dim sim-note">A spread bet at −110 needs 52.4% to make money.{nba ? " Seasons are graded walk-forward against ESPN's closing lines, each pick made only from earlier games."
            : " Long-run this rule wins a little over half its picks; single seasons swing from about 48% to 57%, so a hot stretch (like this one) is mostly the underdog run, not a sure thing."}</p>
        </section>
      )}
      {showParlays && <ParlayRecord plog={plog} />}
      <p className="dim sim-note">Pick a week above to see each game's sims next to what actually happened.</p>
    </div>
  );
}

// ---- prop parlays: book overs, three players (nba/nbasim/parlay.py, nfl/nflsim/parlay.py)
const LEG_CAT = { pts: "PTS", reb: "REB", ast: "AST", pr: "PTS+REB", pa: "PTS+AST", ra: "REB+AST", pra: "PTS+REB+AST",
  pyd: "pass yds", ryd: "rush yds", reyd: "rec yds", rec: "receptions", ptd: "pass TDs", td: "TD", rry: "rush+rec yds" };
const legLine = lg => (lg.cat === "td" && lg.line === 0.5 ? "anytime TD"
  : `${Number.isInteger(lg.line) ? `o${lg.line}` : `${lg.line + 0.5}+`} ${LEG_CAT[lg.cat] || lg.cat}`);
const gameOf = gid => { const [, a, h] = gid.split("_"); return `${a} @ ${h}`; };
const KIND = { safe: "SAFE · 2.00 to 2.50", big: "BIGGER · 3.50 to 5.50" };
// past games: the parlays logged for this game before it started
const loggedParlays = (plog, g) => {
  const gid = `${g.date}_${g.away}_${g.home}`;
  for (const rec of Object.values(plog?.days || plog?.weeks || {})) if (rec.games?.[gid]) return rec.games[gid];
  return null;
};

function ParlayCard({ par, kind, games }) {
  if (!par) return <div className="parl-card"><small>{KIND[kind]}</small><span className="dim">nothing in that price range</span></div>;
  const r = par.result;
  return (
    <div className={`parl-card${r === "W" ? " g" : r === "L" ? " r" : ""}`}>
      <div className="parl-head">
        <small>{KIND[kind]}</small>
        <b>{odds(par.odds)}</b>
        <span><b className="parl-p">{pct(par.p)}</b> to hit</span>
        <span className="dim">the prices alone say {pct(par.p_fd)}</span>
        {r && <Mark r={r} />}
      </div>
      <div className="dim parl-edge" title="Expected return per bet at these odds: our chance x payout - 1. A profit boost multiplies the winnings.">
        model's edge {signedPct(par.p * par.d - 1)} · with a 25% boost {signedPct(par.p * (1 + (par.d - 1) * 1.25) - 1)} · 50% boost {signedPct(par.p * (1 + (par.d - 1) * 1.5) - 1)}
      </div>
      <ol className="parl-legs">
        {par.legs.map(lg => (
          <li key={`${lg.pid}${lg.cat}${lg.line}`}>
            <span className="parl-leg"><b>{lg.n}</b> <span className="dim">{games ? gameOf(lg.gid) : lg.t}</span></span>
            <span className="parl-line">{legLine(lg)}</span>
            <span className="dim parl-odds" title={`sims ${pct(lg.p_sim)}${lg.p_cal != null ? ` (recalibrated ${pct(lg.p_cal)})` : ""} · price ${pct(lg.p_fd)}`}>{odds(lg.o)} · {pct(lg.p)}</span>
            {lg.result ? <span className="parl-res">{lg.actual != null ? `${lg.actual} ` : ""}<Mark r={lg.result} /></span> : <span />}
          </li>
        ))}
      </ol>
    </div>
  );
}

// parlays come per book: {FD: {safe, big}, DK: {safe, big}}
const PBOOKS = { FD: "FanDuel", DK: "DraftKings" };
const hasParlays = sets => !!sets && Object.values(sets).some(x => x && (x.safe || x.big));
const cardParlay = x => x.parlays?.FD?.safe || x.parlays?.DK?.safe || null;
const PB_KEY = "parlay_book_v1";
function useParlayBook(sets) {
  const [b, setB] = useState(() => { try { return localStorage.getItem(PB_KEY) || "FD"; } catch { return "FD"; } });
  const choose = v => { setB(v); try { localStorage.setItem(PB_KEY, v); } catch { /* storage blocked */ } };
  const have = Object.keys(PBOOKS).filter(k => sets?.[k]);
  return [have.includes(b) ? b : have[0] || "FD", choose, have];
}
function BookSeg({ book, setBook, have }) {
  if (have.length < 2) return <span className="dim">{PBOOKS[have[0]] || ""}</span>;
  return <span className="seg">{have.map(k => <button key={k} type="button" className={k === book ? "on" : ""} onClick={() => setBook(k)}>{PBOOKS[k]}</button>)}</span>;
}

// the backtest behind the parlays (meta.parlay_bt[book], from props_bt on real prices)
const signedPct = x => `${x >= 0 ? "+" : ""}${(x * 100).toFixed(0)}%`;
function BtNote({ bt, scope = "game" }) {
  if (!bt) return null;
  const one = (x, lab) => (x ? `${lab} ${x.won}/${x.n} hit (${pct(x.hit)}; we said ${pct(x.expected)}), ${signedPct(x.roi)} return` : null);
  const line = (b, sc) => [one(b?.[`${sc}_safe`], "safe"), one(b?.[`${sc}_big`], "bigger")].filter(Boolean).join("; ");
  const now = line(bt, scope), oos = bt.out_of_season && scope === "game" ? line(bt.out_of_season, "game") : "";
  if (!now) return null;
  return (
    <p className="dim sim-note">
      Backtest on real {bt.book} prices, {bt.games} {bt.season} games: {now}.
      {oos && <> On {bt.out_of_season.games} {bt.out_of_season.season} games it was never fit on: {oos}.</>}
      {" "}{bt.note}
    </p>
  );
}

function ValueLegs({ legs, bt }) {
  if (!legs?.length) return null;
  const s1 = bt?.single, s2 = bt?.out_of_season?.single;
  return (
    <div className="parl-value">
      <div className="sec-title">BEST SINGLE OVERS · the blend rates them 3%+ above the price</div>
      <ol className="parl-legs">
        {legs.map(lg => (
          <li key={`${lg.pid}${lg.cat}${lg.line}`}>
            <span className="parl-leg"><b>{lg.n}</b> <span className="dim">{lg.t}</span></span>
            <span className="parl-line">{legLine(lg)}</span>
            <span className="dim parl-odds">{odds(lg.o)} · {pct(lg.p)}</span>
            <span className="pos">{signedPct(lg.ev)} edge</span>
          </li>
        ))}
      </ol>
      {(s1 || s2) && (
        <p className="dim sim-note">
          Backtest: overs like these returned {s1 ? `${signedPct(s1.roi)} over ${s1.n.toLocaleString()} bets in ${bt.season}` : ""}
          {s1 && s2 ? " and " : ""}{s2 ? `${signedPct(s2.roi)} over ${s2.n} in ${bt.out_of_season.season}` : ""} (every over at those
          odds: about -4% to -8%). Several lines per player count separately there, so the real sample is smaller than it looks.
        </p>
      )}
    </div>
  );
}

function ParlayBox({ sets, value, bt }) {
  const [book, setBook, have] = useParlayBook(sets);
  const pars = sets[book] || {};
  return (
    <section className="panelbox">
      <div className="sec-title sim-ps-head">
        <span>PROP PARLAYS · three players</span>
        <BookSeg book={book} setBook={setBook} have={have} />
      </div>
      <div className="parl-grid">
        <ParlayCard par={pars.safe} kind="safe" />
        <ParlayCard par={pars.big} kind="big" />
      </div>
      <p className="dim sim-note">
        Each leg's chance is a blend of the sims and the book's own price, fitted on a season of real FanDuel and DraftKings
        lines and results (the price carries most of the weight: books are sharp on player lines). The parlay's chance
        multiplies the legs' and adjusts for how often the three hit together in the sims. Odds = the three prices
        multiplied; in a same-game parlay the book prices in how the legs move together, so its price is usually a little lower.
      </p>
      <BtNote bt={bt?.[book]} />
      <ValueLegs legs={value?.[book]} bt={bt?.[book]} />
    </section>
  );
}

// The day's (NFL: week's) parlays: the top pick, then a tab per game with its own.
function SlateParlays({ slates, games, bt }) {
  const keys = Object.keys(slates);
  const [k, setK] = useState(keys[0]);
  const [tab, setTab] = useState("top");
  const [open, setOpen] = useState(true);
  const isDay = /^\d{4}-/.test(k || "");
  const dayGames = (games || []).filter(g => hasParlays(g.parlays) && (!isDay || g.date === k));
  const cur = tab === "top" ? slates[k] || {} : dayGames.find(g => g.id === tab)?.parlays || {};
  const [book, setBook, have] = useParlayBook(cur);
  if (!keys.length) return null;
  const pars = cur[book] || {};
  const pickDay = x => { setK(x); setTab("top"); };
  return (
    <section className="parl-daily">
      <div className="parl-daily-head">
        <button type="button" className="linkbtn" onClick={() => setOpen(!open)}>{open ? "▾" : "▸"}</button>
        <b>PARLAYS</b>
        <span className="dim">same-game, three legs · safe 2.00 to 2.50 · bigger 3.50 to 5.50</span>
        {keys.length > 1 && (
          <span className="seg">{keys.map(x => <button key={x} type="button" className={x === k ? "on" : ""} onClick={() => pickDay(x)}>{/^\d{4}-/.test(x) ? dateLabel(x) : x}</button>)}</span>
        )}
        <BookSeg book={book} setBook={setBook} have={have} />
      </div>
      {open && (
        <>
          <div className="seg parl-tabs">
            <button type="button" className={tab === "top" ? "on" : ""} onClick={() => setTab("top")}>TOP PICK</button>
            {dayGames.map(g => (
              <button key={g.id} type="button" className={tab === g.id ? "on" : ""} onClick={() => setTab(g.id)}>{g.away} @ {g.home}</button>
            ))}
          </div>
          <div className="parl-grid">
            <ParlayCard par={pars.safe} kind="safe" games={tab === "top"} />
            <ParlayCard par={pars.big} kind="big" games={tab === "top"} />
          </div>
          <BtNote bt={bt?.[book]} scope={tab === "top" ? "slate" : "game"} />
        </>
      )}
    </section>
  );
}

function ParlayRecord({ plog }) {
  const rows = {};
  const slate = [];
  const add = (k, one) => { if (one && (one.result === "W" || one.result === "L")) (rows[k] = rows[k] || []).push(one); };
  const recs = Object.entries(plog.days || plog.weeks || {}).sort((a, b) => b[0].localeCompare(a[0]));
  for (const [day, rec] of recs) {
    for (const [book, pars] of Object.entries(rec.slate || rec.daily || {})) {
      for (const [kind, one] of Object.entries(pars || {})) {
        if (!one) continue;
        slate.push({ day, book, kind, one });
        add(`slate|${book}|${kind}`, one);
      }
    }
    for (const books of Object.values(rec.games || {})) {
      for (const [book, pars] of Object.entries(books || {})) {
        for (const [kind, one] of Object.entries(pars || {})) add(`game|${book}|${kind}`, one);
      }
    }
  }
  const order = [];
  for (const scope of ["slate", "game"]) for (const book of Object.keys(PBOOKS)) for (const kind of ["safe", "big"]) order.push(`${scope}|${book}|${kind}`);
  const label = k => { const [scope, book, kind] = k.split("|"); return `${scope === "slate" ? "Top of the day/week" : "Per game"} · ${PBOOKS[book]} · ${kind === "safe" ? "2.00 to 2.50" : "3.50 to 5.50"}`; };
  return (
    <section className="panelbox">
      <div className="sec-title">PROP PARLAYS · logged before the games, graded on the box score</div>
      <table className="bets records">
        <thead><tr><th className="l">Parlay</th><th>Record</th><th>Hit rate</th><th>Expected</th><th>Units (1 a bet)</th></tr></thead>
        <tbody>
          {order.map(k => {
            const xs = rows[k] || [];
            const w = xs.filter(x => x.result === "W").length, n = xs.length;
            const units = xs.reduce((u, x) => u + (x.result === "W" ? x.d - 1 : -1), 0);
            return (
              <tr key={k}>
                <td className="l">{label(k)}</td><td>{n ? `${w}-${n - w}` : "—"}</td><td>{n ? pct(w / n) : ""}</td>
                <td className="dim">{n ? pct(xs.reduce((s2, x) => s2 + x.p, 0) / n) : ""}</td>
                <td className={units > 0 ? "pos" : units < 0 ? "neg" : ""}>{n ? `${units >= 0 ? "+" : ""}${units.toFixed(2)}` : ""}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {slate.length > 0 && (
        <div className="parl-hist">
          {slate.slice(0, 20).map(({ day, book, kind, one }) => (
            <div key={`${day}${book}${kind}`}><div className="dim parl-day">{/^\d{4}-/.test(day) ? dateLabel(day) : day} · {PBOOKS[book]}</div><ParlayCard par={one} kind={kind} games /></div>
          ))}
        </div>
      )}
      <p className="dim sim-note">Voided legs (the player sat) drop out, as at the book. "Expected" is the average chance the picks were given when made - the record should track it over a few hundred parlays, not a few days.</p>
    </section>
  );
}

const wl = r => `${r.w}-${r.l}${r.p ? `-${r.p}` : ""}`;
const rate = r => (r.w + r.l ? `${Math.round((r.w / (r.w + r.l)) * 100)}%` : "");
const rate1 = r => (r.w + r.l ? `${((r.w / (r.w + r.l)) * 100).toFixed(1)}%` : "");

// ---- NBA prop cards (nba/nbasim/top20.py), frozen at the day's first tip-off.
const TOP_N = 20;
const counted = rec => rec.picks.slice(0, rec.limit ?? TOP_N);
const TIERS = [[0, 5], [5, 10], [10, TOP_N]];
const TOP_CARDS = { v2: "Top 20 · v2", v3: "Top 2 · v3", archive: "Earlier cards" };
function cardFor(rec, card) {
  if (card === "archive") return rec.v2 ? null : rec;
  if (!rec.v2) return null;
  const picks = card === "v3" ? rec.shadow.slice(0, 2) : rec.v2;
  return { ...rec, picks, limit: picks.length, done: picks.every(p => p.result) };
}
const decOdds = o => (o == null ? null : 1 + (o > 0 ? o / 100 : 100 / -o));
const tally = xs => {
  const g = xs.filter(x => x.result === "W" || x.result === "L");
  const w = g.filter(x => x.result === "W").length;
  const u = xs.reduce((s, x) => s + (x.result === "W" ? (decOdds(x.o) ?? 1.91) - 1 : x.result === "L" ? -1 : 0), 0);
  const settled = xs.filter(x => x.result).length;
  return { w, l: g.length - w, n: g.length, u, settled, roi: settled ? u / settled : null,
    p: g.length ? g.reduce((s, x) => s + x.p, 0) / g.length : null };
};
const units = u => `${u >= 0 ? "+" : ""}${u.toFixed(1)}u`;
const sideTally = (xs, side) => { const t = tally(xs.filter(x => x.side === side)); return t.n ? `${t.w}/${t.n}` : "—"; };

function Top20() {
  const [log, err] = useJson("/nba_top20.json");
  const [tab, setTab] = useState("today");
  const [card, setCard] = useState("v2");
  const [day, setDay] = useState(null);
  if (err) return <p className="dim sim-empty">No top picks yet. Run <code>{RUN.nba}.run</code>.</p>;
  if (!log) return <p className="dim sim-empty">Loading…</p>;
  const records = Object.fromEntries(Object.entries(log.days).map(([d, rec]) => [d, cardFor(rec, card)]).filter(([, rec]) => rec));
  const days = Object.keys(records).sort();
  const open = days.filter(d => !records[d].done);
  const graded = days.filter(d => records[d].done && tally(counted(records[d])).settled).reverse();
  const upcoming = open.length ? open : days.slice(-1);
  const pickDay = tab === "today" ? (upcoming.includes(day) ? day : upcoming[0]) : (graded.includes(day) ? day : graded[0]);
  const tiers = card === "v3" ? [] : TIERS;
  const showArchive = tab === "history" && Object.values(log.days).some(rec => !rec.v2);
  const view = pickDay && <TopDay key={`${card}-${pickDay}`} d={pickDay} rec={records[pickDay]} label={TOP_CARDS[card]} tiers={tiers} />;
  return (
    <>
      <div className="sim-weekpick">
        <span className="seg" role="group" aria-label="Prop card">
          {(showArchive ? ["v2", "v3", "archive"] : ["v2", "v3"]).map(id => (
            <button key={id} type="button" className={card === id ? "on" : ""} aria-pressed={card === id}
              onClick={() => { setCard(id); setDay(null); }}>{TOP_CARDS[id]}</button>
          ))}
        </span>
        <span className="seg" role="group" aria-label="Card date range">
          <button type="button" className={tab === "today" ? "on" : ""} aria-pressed={tab === "today"} onClick={() => {
            setTab("today"); setDay(null); if (card === "archive") setCard("v2");
          }}>TODAY</button>
          <button type="button" className={tab === "history" ? "on" : ""} aria-pressed={tab === "history"}
            onClick={() => { setTab("history"); setDay(null); }}>HISTORY</button>
        </span>
        {tab === "today" && upcoming.length > 1 && (
          <span className="seg weeks">
            {upcoming.map(d => <button key={d} type="button" className={pickDay === d ? "on" : ""} onClick={() => setDay(d)}>{dateLabel(d)}</button>)}
          </span>
        )}
        {tab === "today" && <span className="dim sim-weeknote">Main-line singles · locked at first tip-off</span>}
      </div>
      <div className="sim-body">
        <div className="sim-detail">
          {tab === "today"
            ? (view || <p className="dim">No picks for this card yet.</p>)
            : <TopHistory records={records} graded={graded} sel={pickDay} onPick={setDay} label={TOP_CARDS[card]}
                tiers={tiers} view={view} archive={card === "archive"} />}
        </div>
      </div>
    </>
  );
}

function TopDay({ d, rec, label, tiers }) {
  const [peek, setPeek] = useState(null);
  const xs = counted(rec);
  const t = tally(xs);
  const any = xs.some(x => x.result);
  return (
    <section className="panelbox">
      <div className="sec-title">
        {label} · {dateLabel(d)} · {any ? `${t.w}-${t.l} · ${units(t.u)}` : `${xs.length} picks`}
        {rec.invalid && <span className="neg"> · VOID ({rec.invalid}) - not counted</span>}
        <span className="dim"> · picked {rec.made}{rec.backfill ? " (rebuilt from that day's saved sims)" : ""}</span>
      </div>
      {xs.length ? <table className="bets toplist">
        <thead><tr><th>#</th><th className="l">Player</th><th className="l">Pick</th><th>Sims</th><th title="Blended chance: the sims pulled toward the price (what the ranking uses)">Model</th><th title="Expected return per 1u at the best price">EV</th><th>Sim median</th><th>Best price</th><th className="l">Game</th>{any && <><th>Actual</th><th>Result</th></>}</tr></thead>
        <tbody>
          {xs.flatMap((x, i) => [
            ...tiers.filter(([lo]) => lo === i).map(([lo, hi]) => {
              const tt = tally(xs.slice(lo, hi));
              return (
                <tr key={`tier-${lo}`} className="tierrow">
                  <td colSpan={any ? 11 : 9} className="l"><b>Picks {lo + 1}–{Math.min(hi, xs.length)}</b> <span className="dim">{any && tt.n ? `${tt.w}-${tt.l} · ${units(tt.u)}` : ""}</span></td>
                </tr>
              );
            }),
            <tr key={x.pid}>
              <td className="dim">{i + 1}</td>
              <td className="l"><button type="button" className="linkname" onClick={() => setPeek(x)}
                title="Show his board row"><b>{x.n}</b></button> <span className="dim">{x.t}</span></td>
              <td className="l"><b>{x.side === "over" ? "Over" : "Under"} {x.line} {LEG_CAT[x.cat] || x.cat}</b></td>
              <td><b>{pct(x.p)}</b></td>
              <td>{x.pb != null ? pct(x.pb) : "—"}</td>
              <td className={x.ev > 0 ? "pos" : x.ev != null ? "neg" : "dim"}>{x.ev != null ? `${x.ev >= 0 ? "+" : ""}${(100 * x.ev).toFixed(0)}%` : "—"}</td>
              <td className="dim">{x.med ?? "—"}</td>
              <td>{odds(x.o)} {x.book && <span className="dim">{x.book}</span>}</td>
              <td className="l dim">{gameOf(x.gid)}{(x.flags || []).includes("big_dog") &&
                <span className="neg" title={`his team is a ${-x.spread}-point underdog: blowout risk for an over, so it is listed below the rest`}> ⚠ big underdog</span>}</td>
              {any && <><td>{x.actual ?? "—"}</td><td><Mark r={x.result} /></td></>}
            </tr>,
          ])}
        </tbody>
      </table> : <p className="dim sim-note">No ranked picks for this slate.</p>}
      {peek && <PickPeek x={peek} onClose={() => setPeek(null)} />}
      {!!xs.length && <p className="dim sim-note">DNPs void. Exact ties push. Results use the posted prices and box scores.</p>}
    </section>
  );
}

/** The pick's row as it appears on the board (same columns); the portrait opens the full player page. */
function PickPeek({ x, onClose }) {
  const b = useContext(BoardCtx);
  if (!b) return null;
  const { D, columns, ctx, onOpenPlayer } = b;
  const raw = D.bookRows.find(r => String(r.pid) === String(x.pid) && r.cat === x.cat && r.line === x.line && r.game === x.gid);
  const row = raw ? { ...calcRow(D, raw, x.side), side: x.side } : null;
  const P = D.players[x.pid] || {};
  return (
    <div className="peek" role="dialog" aria-label={`${x.n} board row`}>
      <div className="peek-h">
        <button type="button" className="peek-photo" onClick={() => raw && onOpenPlayer(raw.key, x.side)}
          title="Open his full player page">
          {P.img ? <img src={P.img} alt="" onError={e => (e.currentTarget.style.visibility = "hidden")} /> : <span>{x.n[0]}</span>}
          <small>open page ›</small>
        </button>
        <b>{x.n}</b> <span className="dim">{x.side === "over" ? "Over" : "Under"} {x.line} {LEG_CAT[x.cat] || x.cat}</span>
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
      </div>
      {row ? (
        <div className="wrap peek-wrap">
          <table>
            <thead><tr>{columns.filter(c => c.k !== "leg").map(c => <th key={c.k}>{c.l}</th>)}</tr></thead>
            <tbody><tr className="row">{columns.filter(c => c.k !== "leg").map(c => <Fragment key={c.k}>{c.td(row, ctx)}</Fragment>)}</tr></tbody>
          </table>
        </div>
      ) : <p className="dim">This line is no longer on the board.</p>}
    </div>
  );
}

function TopHistory({ records, graded, sel, onPick, label, tiers, view, archive }) {
  if (!graded.length) return <p className="dim">No graded results for {label} yet.</p>;
  // a day settled as invalid (e.g. picked before the injury report) is listed but not counted
  const valid = graded.filter(d => !records[d].invalid);
  const all = valid.flatMap(d => counted(records[d]));
  const t = tally(all);
  return (
    <>
      <section className="panelbox">
        <div className="sec-title">{label} · {valid.length} graded days</div>
        {!!tiers.length && <div className="sim-kpis">
          {tiers.map(([lo, hi]) => {
            const tt = tally(valid.flatMap(d => counted(records[d]).slice(lo, hi)));
            return tt.settled ? <Kpi key={lo} label={`Picks ${lo + 1}–${hi}`} v={units(tt.u)} sub={`${tt.w}-${tt.l} · ${pct1(tt.roi)} ROI`}
              t={tt.u > 0 ? "g" : "r"} /> : null;
          })}
        </div>}
        <div className="sim-kpis">
          <Kpi label="Record" v={`${t.w}-${t.l}`} t={t.w / t.n >= 0.55 ? "g" : t.w / t.n >= 0.5 ? "y" : "r"} />
          <Kpi label="Profit" v={units(t.u)} sub={t.roi == null ? "—" : `${pct1(t.roi)} ROI at 1u per pick`} />
          <Kpi label="Sims said" v={t.p == null ? "—" : pct(t.p)} sub="average chance given" />
          <Kpi label="Overs" v={sideTally(all, "over")} />
          <Kpi label="Unders" v={sideTally(all, "under")} />
        </div>
        <table className="bets records topdays">
          <thead><tr><th className="l">Day</th><th>Record</th><th>Profit</th><th>Sims said</th><th>Overs</th><th>Unders</th></tr></thead>
          <tbody>
            {graded.map(d => {
              const xs = counted(records[d]), r = tally(xs);
              if (records[d].invalid) return (
                <tr key={d} className={`void${d === sel ? " best" : ""}`} onClick={() => onPick(d)}>
                  <td className="l">{dateLabel(d)}</td>
                  <td className="dim"><s>{r.w}-{r.l}</s></td>
                  <td colSpan={4} className="l dim">VOID · {records[d].invalid} · not counted</td>
                </tr>
              );
              return (
                <tr key={d} className={d === sel ? "best" : ""} onClick={() => onPick(d)}>
                  <td className="l">{dateLabel(d)}</td>
                  <td>{r.w}-{r.l}</td>
                  <td className={r.u > 0 ? "pos" : r.u < 0 ? "neg" : "dim"}>{units(r.u)}</td>
                  <td className="dim">{r.p == null ? "—" : pct(r.p)}</td>
                  <td>{sideTally(xs, "over")}</td>
                  <td>{sideTally(xs, "under")}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <p className="dim sim-note">Select a day to view its saved picks.{archive && " Earlier cards include some dates rebuilt from pre-tip simulations."}</p>
      </section>
      {view}
    </>
  );
}
