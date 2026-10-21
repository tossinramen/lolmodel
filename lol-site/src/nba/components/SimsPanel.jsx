import { useEffect, useMemo, useState } from "react";
import { useDraggable } from "../lib/useDraggable";
import { dateLabel } from "../lib/format";

// The week's game sims from /nfl_sims.json (python -m nflsim.run): every game
// played 5,000 times snap by snap. Fetched once, on first open.
let cache = null;
function useSims() {
  const [sims, setSims] = useState(cache);
  const [err, setErr] = useState(null);
  useEffect(() => {
    if (cache) return;
    fetch("/nfl_sims.json", { cache: "no-store" })
      .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
      .then(j => { cache = j; setSims(j); })
      .catch(setErr);
  }, []);
  return [sims, err];
}

/** prop (pid, cat, line) -> simulated P(over), for the board's SIM % column. */
export function useSimIndex(enabled) {
  const [sims] = useSimsMaybe(enabled);
  return useMemo(() => {
    const idx = new Map();
    for (const g of sims?.games || []) {
      for (const p of g.players) for (const o of p.props) idx.set(`${p.pid}|${o.cat}|${o.line}`, o.over);
    }
    return idx;
  }, [sims]);
}
function useSimsMaybe(enabled) {
  const [sims, setSims] = useState(cache);
  useEffect(() => {
    if (!enabled || cache) return;
    fetch("/nfl_sims.json", { cache: "no-store" })
      .then(r => (r.ok ? r.json() : null))
      .then(j => { if (j) { cache = j; setSims(j); } })
      .catch(() => {});
  }, [enabled]);
  return [sims];
}

const pct = p => `${Math.round(p * 100)}%`;
const fair = p => (p > 0 && p < 1 ? (1 / p).toFixed(2) : "—");
const tone = p => (p >= 0.58 ? "g" : p >= 0.45 ? "y" : "r");
const signed = x => (x > 0 ? `+${x}` : `${x}`);
// spread the market quotes from the home side; a negative number favours home
const homeLine = s => (s == null ? null : -s);

const CAT = { pyd: "Pass Yds", ptd: "Pass TD", cmp: "Cmp", att: "Att", int: "INT", ryd: "Rush Yds", car: "Car",
  rec: "Rec", tgt: "Tgt", reyd: "Rec Yds", rry: "Rush+Rec", pry: "Pass+Rush", td: "Anytime TD", rtd: "Rush TD", retd: "Rec TD" };

export function SimsPanel({ onClose }) {
  const drag = useDraggable();
  const [sims, err] = useSims();
  const [sel, setSel] = useState(null);
  const games = sims?.games || [];
  const g = games.find(x => x.id === sel) || games[0];
  return (
    <aside className="parlay modal simpop" ref={drag.ref} style={drag.style} role="dialog" aria-label="Game sims">
      <header onMouseDown={drag.onMouseDown}>
        <b>GAME SIMS</b>
        {sims && <span className="dim">week {sims.meta.week} · {sims.meta.sims.toLocaleString()} sims per game · {sims.meta.generated}</span>}
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
      </header>
      {err ? <p className="dim sim-empty">No sims yet. Run <code>python -m nflsim.run</code> from nfl/.</p>
        : !sims ? <p className="dim sim-empty">Loading sims…</p>
        : (
          <div className="sim-body">
            <nav className="sim-list">
              {games.map(x => (
                <button key={x.id} type="button" className={`sim-card${x === g ? " on" : ""}`} onClick={() => setSel(x.id)}>
                  <div className="sim-card-head"><b>{x.away} @ {x.home}</b><span className="dim">{dateLabel(x.date)}</span></div>
                  <WinBar g={x} />
                  <div className="dim">median {x.away} {x.score.away.q[2]} – {x.score.home.q[2]} {x.home}</div>
                </button>
              ))}
            </nav>
            {g && <GameDetail key={g.id} g={g} />}
          </div>
        )}
    </aside>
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

function GameDetail({ g }) {
  const m = g.market || {};
  const medMargin = g.score.margin.q[2];
  const fairHome = -medMargin;
  return (
    <div className="sim-detail">
      <section className="panelbox">
        <div className="sim-title">
          <b>{g.away} @ {g.home}</b>
          <span className="dim">{dateLabel(g.date)} · {g.time}</span>
        </div>
        <WinBar g={g} big />
        <div className="sim-kpis">
          <Kpi label="Median score" v={`${g.away} ${g.score.away.q[2]} – ${g.score.home.q[2]} ${g.home}`}
            sub={`avg ${g.score.away.m} – ${g.score.home.m}`} />
          <Kpi label="Sim line" v={`${g.home} ${signed(fairHome)}`}
            sub={m.spread != null ? `market ${g.home} ${signed(homeLine(m.spread))}` : "no market line"} />
          <Kpi label="Sim total" v={g.score.total.m} sub={m.total != null ? `market ${m.total}` : "no market total"} />
          {m.home_cover != null && (
            <Kpi label={`${g.home} ${signed(homeLine(m.spread))} covers`} v={pct(m.home_cover)} t={tone(m.home_cover)}
              sub={`${g.away} ${signed(-homeLine(m.spread))}: ${pct(1 - m.home_cover - (m.push || 0))}`} />
          )}
          {m.over != null && (
            <Kpi label={`Over ${m.total}`} v={pct(m.over)} t={tone(m.over)} sub={`under ${pct(1 - m.over)}`} />
          )}
          {m.win_home != null && (
            <Kpi label={`Market ${g.home} win`} v={pct(m.win_home)} sub={`sim ${pct(g.win.home + g.win.tie / 2)}`} />
          )}
        </div>
        <div className="sim-meta dim">
          QBs: {g.away} {g.qb[g.away]} · {g.home} {g.qb[g.home]}
          {[g.away, g.home].map(t => (g.out?.[t]?.length ? <span key={t}> · <span className="neg">{t} out:</span> {g.out[t].join(", ")}</span> : null))}
        </div>
      </section>

      <section className="sim-charts">
        <div className="panelbox">
          <div className="sec-title">MARGIN ({g.home} minus {g.away})</div>
          <Hist counts={g.margin_hist} lo={-40} mark={m.spread != null ? m.spread : null}
            markLabel={m.spread != null ? `spread ${g.home} ${signed(homeLine(m.spread))}` : null}
            fmt={x => (x > 0 ? `${g.home} by ${x}` : x < 0 ? `${g.away} by ${-x}` : "tie")} n={g.sims}
            ticks={[-28, -14, 0, 14, 28]} tickFmt={x => (x > 0 ? `${g.home} +${x}` : x < 0 ? `${g.away} +${-x}` : "0")} />
        </div>
        <div className="panelbox">
          <div className="sec-title">TOTAL POINTS</div>
          <Hist counts={g.total_hist} lo={0} mark={m.total ?? null} markLabel={m.total != null ? `total ${m.total}` : null}
            fmt={x => `${x} points`} n={g.sims} clip={[10, 85]} ticks={[20, 30, 40, 50, 60, 70, 80]} />
        </div>
      </section>
      <div className="sim-tops dim">Most likely finals:{" "}
        {g.top_scores.map(s => <span key={`${s.home}-${s.away}`} className="chip">{g.away} {s.away}–{s.home} {g.home} <small>{(s.p * 100).toFixed(1)}%</small></span>)}
      </div>

      <Typical g={g} />
      <PlayerSims g={g} />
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

/** Single-series histogram: gold bars, a dashed marker at the market number,
 *  hover any bar for its share of the sims. */
function Hist({ counts, lo, mark, markLabel, fmt, n, clip, ticks, tickFmt }) {
  const [hover, setHover] = useState(null);
  let xs = counts.map((c, i) => ({ x: lo + i, c }));
  if (clip) xs = xs.filter(d => d.x >= clip[0] && d.x <= clip[1]);
  const W = 520, H = 150, pad = 18, bw = (W - 2) / xs.length;
  const max = Math.max(...xs.map(d => d.c), 1);
  const X = x => (x - xs[0].x) * bw + 1;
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
        {mark != null && mark >= xs[0].x && mark <= xs.at(-1).x && (
          <line className="lineMark" x1={X(mark) + bw / 2} x2={X(mark) + bw / 2} y1={0} y2={H} strokeWidth={2} />
        )}
        {ticks.filter(t => t >= xs[0].x && t <= xs.at(-1).x).map(t => (
          <text key={t} x={X(t) + bw / 2} y={H + 14} textAnchor="middle">{tickFmt ? tickFmt(t) : t}</text>
        ))}
      </svg>
      <div className="hist-tip dim">
        {hover ? <><b>{fmt(hover.x)}</b>: {(hover.c / n * 100).toFixed(1)}% of sims</> : markLabel ? <>dashed line: {markLabel}</> : " "}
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
      <p className="dim sim-note">The one sim, of the {g.win.home >= g.win.away ? g.home : g.away} wins, whose final score and key players sit closest to their medians across all {g.sims.toLocaleString()} sims.</p>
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
  return (
    <section className="panelbox">
      <div className="sec-title sim-ps-head">
        <span>PLAYER SIMS · median (10th–90th percentile)</span>
        <span className="seg">
          {[g.away, g.home].map(t => <button key={t} type="button" className={team === t ? "on" : ""} onClick={() => setTeam(t)}>{t}</button>)}
        </span>
      </div>
      <table className="psims">
        <thead><tr><th className="l">Player</th><th>Stat lines</th><th>TD</th><th className="l">Props: sim P(over) · fair odds</th></tr></thead>
        <tbody>
          {rows.map(p => (
            <tr key={p.pid}>
              <td className="l"><b>{p.n}</b> <span className="dim">{p.p}</span></td>
              <td className="l">
                {Object.entries(p.s).map(([c, s]) => (
                  <span key={c} className="stat" title={`${CAT[c] || c}: avg ${s.m}, 25th–75th ${s.q[1]}–${s.q[3]}`}>
                    <small>{CAT[c] || c}</small> <b>{Math.round(s.q[2])}</b> <span className="dim">({Math.round(s.q[0])}–{Math.round(s.q[4])})</span>
                  </span>
                ))}
              </td>
              <td className="tdp">{pct(p.td)}</td>
              <td className="l">
                {p.props.some(o => o.main) ? p.props.filter(o => o.main).map(o => (
                  <span key={`${o.cat}${o.line}`} className={`propchip ${tone(o.over)}`}
                    title={`sim median ${o.med}${o.best_o ? ` · best book over ${o.best_o > 0 ? "+" : ""}${o.best_o}` : ""}`}>
                    {CAT[o.cat] || o.cat} o{o.line}: <b>{pct(o.over)}</b> <small>{fair(o.over)}</small>
                  </span>
                )) : <span className="dim">—</span>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}
