// Everything about one prop in a single draggable popup: the chart, season
// averages, today's injuries for the game (with how this player does with and
// without each injured teammate), the opponent's defence vs a slot, recent
// games, the player opposite, both lineups and both rotations.
import { useEffect, useMemo, useState } from "react";
import { normalize } from "../lib/board";
import { fmt1 } from "../lib/format";
import { useDraggable } from "../lib/useDraggable";
import { GameChart, SeasonTable } from "./PlayerStats";
import { GameInjuries } from "./InjuryPanel";
import { DefenceTable, Depth, History, Lineup } from "./MatchupPanel";

const keyOf = g => `${g[0]}|${g[1]}`;

/** How this player has done in games with vs without a teammate.
 *  Two players were teammates in a game exactly when they share its date AND
 *  opponent (an opponent plays once a day, and opponents of each other would
 *  list different opponents). "Without" only counts games from their first
 *  shared game on, so seasons before they were teammates are not mistaken for
 *  games the teammate missed. */
function withWithout(D, pid, cat, line, matePid) {
  const me = D.logs[pid] || [], mate = D.logs[matePid] || [];
  const mateKeys = new Set(mate.map(keyOf));
  const v = D.values(pid, cat);
  const shared = me.filter(g => mateKeys.has(keyOf(g)));
  if (!shared.length) return null;
  const lo = shared.map(g => g[0]).sort()[0];
  const sum = idx => {
    if (!idx.length) return null;
    const vals = idx.map(i => v[i]);
    return {
      gp: idx.length,
      avg: vals.reduce((a, b) => a + b, 0) / idx.length,
      min: idx.reduce((a, i) => a + (me[i][D.I[D.sp.usage.field]] || 0), 0) / idx.length,
      hit: vals.filter(x => x > line).length / idx.length,
    };
  };
  const withI = [], withoutI = [];
  me.forEach((g, i) => {
    if (mateKeys.has(keyOf(g))) withI.push(i);
    else if (g[0] >= lo) withoutI.push(i);
  });
  return { keys: mateKeys, lo, with: sum(withI), without: sum(withoutI) };
}

function Split({ label, s, unit }) {
  if (!s) return <span className="ww-cell dim">{label}: no games</span>;
  return (
    <span className="ww-cell">
      <b>{label}</b> {fmt1(s.avg)} <span className="dim">avg · {fmt1(s.min)} {unit} · {s.gp} gp ·</span>{" "}
      <span className={s.hit >= 0.5 ? "pos" : "neg"}>{Math.round(s.hit * 100)}% over</span>
    </span>
  );
}

export function PlayerPanel({ D, row, side, hasCustom, onLine, onClose }) {
  const drag = useDraggable();
  const P = D.players[row.pid] || {};
  const myTeam = P.t, opp = row.opp, line = row.c.L, cat = row.cat;
  const POS = D.sp.positions;
  // The player's own slot, else his position group, else the first position.
  const ownSlot = POS.includes(P.p) ? P.p : POS.includes(P.g) ? P.g : POS[0];
  const [slot, setSlot] = useState(ownSlot);
  const [restrict, setRestrict] = useState(null);
  const [draft, setDraft] = useState(String(line));
  useEffect(() => setDraft(String(line)), [line]);
  useEffect(() => { setRestrict(null); setSlot(ownSlot); }, [row.pid, ownSlot]);

  const commit = () => {
    const x = parseFloat(draft);
    if (Number.isNaN(x)) setDraft(String(line));
    else if (x !== line) onLine(x);
  };

  const game = (D.lineups || []).find(g =>
    (g.home === myTeam && g.away === opp) || (g.away === myTeam && g.home === opp));
  const mySide = game && (game.home === myTeam ? game.sides.home : game.sides.away);
  const oppSide = game && (game.home === opp ? game.sides.home : game.sides.away);
  const injGame = (D.injury_games || []).find(g =>
    (g.home === myTeam && g.away === opp) || (g.away === myTeam && g.home === opp));
  const outNames = useMemo(() => new Set(Object.values((injGame && injGame.teams) || {})
    .flat().filter(r => /out|doubt/i.test(r.status)).map(r => r.n)), [injGame]);

  // with/without for each injured teammate we can match to a game log
  const mates = useMemo(() => ((injGame && injGame.teams[myTeam]) || [])
    .filter(r => r.pid && r.pid !== row.pid)
    .map(r => ({ ...r, ww: withWithout(D, row.pid, cat, line, r.pid) })),
  [D, injGame, myTeam, row.pid, cat, line]);

  const counterpart = useMemo(() => {
    const posted = oppSide && oppSide.players && oppSide.players.find(p => p.pos === slot);
    if (!posted) return null;
    const key = normalize(posted.name);
    const hit = Object.keys(D.players).find(id => normalize(D.players[id].n) === key);
    return hit ? { pid: hit, n: D.players[hit].n } : { pid: null, n: posted.name };
  }, [D, oppSide, slot]);

  const restrictLabel = restrict &&
    `${restrict.mode === "with" ? "with" : "without"} ${restrict.n}`;

  return (
    <aside className="parlay modal playerpop" ref={drag.ref} style={drag.style}
      role="dialog" aria-label={`${P.n} details`}>
      <header onMouseDown={drag.onMouseDown}>
        <span className="who">
          <b>{P.n}</b>
          <span className="chip">{myTeam}</span>
          <span className="chip">{P.p}</span>
          <span className="dim">vs {opp}{game ? ` · ${game.time}` : ""}</span>
        </span>
        <label className="lineedit">
          Line{" "}
          <input type="number" step="0.5" value={draft} onChange={e => setDraft(e.target.value)}
            onBlur={commit} onKeyDown={e => e.key === "Enter" && commit()} />
        </label>
        {hasCustom && <button type="button" className="linkbtn" onClick={() => onLine(null)}>reset to {row.line}</button>}
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
      </header>

      <div className="mt-body">
        <div className="panelbox"><GameChart D={D} r={row} side={side} /></div>
        <div className="panelbox"><SeasonTable D={D} pid={row.pid} /></div>

        <section className="panelbox">
          <div className="sec-title">INJURIES · THIS GAME</div>
          {injGame ? <GameInjuries game={injGame} /> : <p className="dim">No injury report for this game yet.</p>}
          {mates.length > 0 && (
            <div className="ww">
              <div className="grp">{P.n} with / without injured teammates</div>
              {mates.map(m => (
                <div key={m.n} className="ww-row">
                  <span className="ww-name"><b>{m.n}</b> <span className="dim">{m.status}</span></span>
                  {m.ww ? (
                    <>
                      <Split label="With" s={m.ww.with} unit={D.sp.usage.label.toLowerCase()} />
                      <Split label="Without" s={m.ww.without} unit={D.sp.usage.label.toLowerCase()} />
                      <span className="ww-btns">
                        {["with", "without"].map(mode => (
                          <button key={mode} type="button"
                            className={restrict && restrict.n === m.n && restrict.mode === mode ? "on" : ""}
                            onClick={() => setRestrict(cur =>
                              cur && cur.n === m.n && cur.mode === mode
                                ? null : { n: m.n, mode, keys: m.ww.keys, lo: m.ww.lo })}>
                            {mode === "with" ? "With" : "Without"}
                          </button>
                        ))}
                      </span>
                    </>
                  ) : <span className="dim">never played together in the games on file</span>}
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="panelbox">
          <div className="sec-title">MATCHUP</div>
          <div className="mt-slots">
            <span className="grp">{opp} defence vs</span>
            {POS.map(s => (
              <button key={s} type="button" className={s === slot ? "on" : ""}
                onClick={() => setSlot(s)}>{s}</button>
            ))}
          </div>
          <DefenceTable D={D} team={opp} slot={slot} side={side} />
        </section>

        <section className="panelbox">
          <History D={D} pid={row.pid} cat={cat} line={line} restrict={restrict}
            title={`${P.n} · last 10${restrictLabel ? ` ${restrictLabel}` : ""}`} />
        </section>

        {counterpart && (
          <section className="panelbox">
            {counterpart.pid
              ? <History D={D} pid={counterpart.pid} cat={cat} line={line}
                  title={`${counterpart.n} · opposite ${slot}`} />
              : <p className="dim">Opposite {slot} is {counterpart.n} — no game log on the board.</p>}
          </section>
        )}

        <section className="panelbox">
          <div className="sec-title">{D.sp.hasLineups ? "LINEUPS & DEPTH" : "DEPTH CHART"}</div>
          {D.sp.hasLineups && (game ? (
            <div className="mt-lineups">
              <Lineup D={D} team={myTeam} side={mySide} />
              <Lineup D={D} team={opp} side={oppSide} />
            </div>
          ) : <p className="dim">Rotowire has not posted a lineup for this game yet.</p>)}
          <div className="mt-depths">
            <Depth D={D} team={myTeam} slot={slot} outNames={outNames} />
            <Depth D={D} team={opp} slot={slot} outNames={outNames} />
          </div>
        </section>
      </div>
    </aside>
  );
}
