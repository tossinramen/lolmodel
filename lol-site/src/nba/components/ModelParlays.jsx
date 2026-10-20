import { useMemo, useState } from "react";
import { BOOKS } from "../lib/board";
import { buildParlay } from "../lib/parlay";
import { useDraggable } from "../lib/useDraggable";

const DEFAULT_TARGET = 2;
const DEFAULT_LEGS = 3;
const STEP = 0.5;

const sideChar = side => (side === "over" ? "o" : "u");
const pct = x => `${Math.round(x * 100)}%`;

function Parlay({ D, built, onDrop }) {
  const g = D.gamesById[built.game];
  return (
    <li>
      <div className="mp-head">
        <b>{g ? `${g.away} @ ${g.home}` : built.game}</b>
        <span className="dim">{g?.time}</span>
        <span className="mp-total">{built.total.toFixed(2)}</span>
      </div>
      <ul className="mp-legs">
        {built.legs.map(l => {
          const P = D.players[l.pid] || { n: l.pid };
          return (
            <li key={l.key}>
              {P.img && <img src={P.img} alt="" loading="lazy"
                onError={e => (e.currentTarget.style.visibility = "hidden")} />}
              <span className="mp-name">{P.n}</span>
              <span className="mp-prop">
                {sideChar(l.side)}{l.line} {D.cats[l.cat]}
                {!l.main && <span className="tag alt">ALT</span>}
              </span>
              <span className="mp-est" title="Model estimate for this leg">{pct(l.p)}</span>
              <span className="mp-odds">{l.dec.toFixed(2)}</span>
              <span className="bk">{BOOKS[l.book] || l.book}</span>
              <button type="button" className="swap" title={`Swap ${P.n} out and rebuild`}
                onClick={() => onDrop(built.game, l.pid)}>⇄</button>
            </li>
          );
        })}
      </ul>
      {/* No EV figure here on purpose: multiplying an uncalibrated hit-rate
          estimate by the price produces huge positive numbers that read as a
          betting edge rather than as what they are. */}
      <div className="mp-foot">
        <span>{built.legs.length} legs</span>
        <span>model est {pct(built.prob)}</span>
        <span className="dim">book implies {pct(1 / built.total)}</span>
        {!built.reachedTarget && <span className="neg">below target</span>}
      </div>
    </li>
  );
}

export function ModelParlays({ D, games, target, setTarget, legs, setLegs, onClose }) {
  // Players swapped out per game, so a late scratch does not kill the slip.
  const drag = useDraggable();
  const [dropped, setDropped] = useState({});
  const onDrop = (game, pid) =>
    setDropped(d => ({ ...d, [game]: [...(d[game] || []), pid] }));
  const built = useMemo(
    () => games.map(id =>
      // Exactly `legs` legs: the target is reached by moving lines, never by
      // quietly adding players past the count that was asked for.
      buildParlay(D, id, { target, minLegs: legs, maxLegs: legs, exclude: dropped[id] || [] }))
      .filter(Boolean),
    [D, games, target, legs, dropped]);

  const isDefault = target === DEFAULT_TARGET && legs === DEFAULT_LEGS;

  return (
    <aside className="parlay mp" ref={drag.ref} style={drag.style}
      role="dialog" aria-label="Model's parlays">
      <header onMouseDown={drag.onMouseDown}>
        <b>MODEL&apos;S PARLAYS</b>
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
      </header>

      <div className="mp-controls">
        <label>
          Target odds
          <span className="stepper">
            <button type="button" onClick={() => setTarget(t => Math.max(1.5, +(t - STEP).toFixed(2)))}
              aria-label="Lower target odds">−</button>
            <b>{target.toFixed(2)}</b>
            <button type="button" onClick={() => setTarget(t => +(t + STEP).toFixed(2))}
              aria-label="Raise target odds">+</button>
          </span>
        </label>
        <label>
          Legs
          <span className="stepper">
            <button type="button" onClick={() => setLegs(n => Math.max(2, n - 1))}
              aria-label="Fewer legs">−</button>
            <b>{legs}</b>
            <button type="button" onClick={() => setLegs(n => Math.min(6, n + 1))}
              aria-label="More legs">+</button>
          </span>
        </label>
        {Object.keys(dropped).length > 0 && (
          <button type="button" className="linkbtn" onClick={() => setDropped({})}>
            restore swapped-out players
          </button>
        )}
        {isDefault
          ? <span className="dim">default: {DEFAULT_LEGS} legs to {DEFAULT_TARGET.toFixed(2)}</span>
          : <button type="button" className="linkbtn"
              onClick={() => { setTarget(DEFAULT_TARGET); setLegs(DEFAULT_LEGS); }}>
              reset to default ({DEFAULT_LEGS} legs to {DEFAULT_TARGET.toFixed(2)})
            </button>}
      </div>

      {built.length === 0 ? (
        <p className="parlay-empty">No games selected, or no priced lines to build from.</p>
      ) : (
        <ul className="mp-games">
          {built.map(b => <Parlay key={b.game} D={D} built={b} onDrop={onDrop} />)}
        </ul>
      )}

    </aside>
  );
}
