import { decimalOdds, fmt1 } from "../lib/format";
import { BOOKS } from "../lib/board";
import { useDraggable } from "../lib/useDraggable";

const sideChar = side => (side === "over" ? "o" : "u");

/** One leg's stat line: whatever the board already knows about that player. */
function LegStats({ D, l }) {
  const g = D.gamesById[l.game];
  const at = g && g.home === l.opp ? "@ " : "vs ";
  const bits = [];
  if (l.l5avg != null) bits.push(`L5 ${fmt1(l.l5avg)}`);
  if (l.l10avg != null) bits.push(`L10 ${fmt1(l.l10avg)}`);
  if (l.proj != null) bits.push(`Proj ${fmt1(l.proj)}`);
  if (l.l10 && l.l10.n) bits.push(`hit ${l.l10.h}/${l.l10.n}`);
  return (
    <div className="leg-stats">
      {l.opp && <span>{at}{l.opp}{l.rank ? ` · rank ${l.rank}` : ""}</span>}
      {bits.length > 0 && <span>{bits.join(" · ")}</span>}
    </div>
  );
}

export function ParlayBuilder({ D, legs, onRemove, onClear, onClose }) {
  const drag = useDraggable();
  // A leg with no book price (MODEL rows, or a side the book does not offer)
  // cannot be priced, so it is shown but left out of the multiplication - and
  // called out, so the total is never read as covering more than it does.
  const priced = legs.filter(l => decimalOdds(l.american) != null);
  const total = priced.reduce((acc, l) => acc * decimalOdds(l.american), 1);
  const unpriced = legs.length - priced.length;

  return (
    <aside className="parlay" ref={drag.ref} style={drag.style}
      role="dialog" aria-label="Parlay builder">
      <header onMouseDown={drag.onMouseDown}>
        <b>PARLAY BUILDER</b>
        <span className="dim">{legs.length} leg{legs.length === 1 ? "" : "s"}</span>
        {legs.length > 0 && (
          <button type="button" className="linkbtn" onClick={onClear}>clear</button>
        )}
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
      </header>

      {legs.length === 0 ? (
        <p className="parlay-empty">
          Add selections with the <b>+</b> in the first column.
        </p>
      ) : (
        <ul className="legs">
          {legs.map(l => {
            const P = D.players[l.pid] || { n: l.pid, t: "", p: "" };
            const dec = decimalOdds(l.american);
            return (
              <li key={l.k}>
                {P.img && (
                  <img src={P.img} alt="" loading="lazy"
                    onError={e => (e.currentTarget.style.visibility = "hidden")} />
                )}
                <div className="leg-main">
                  <div className="leg-top">
                    <b>{P.n}</b>
                    <span className="dim">{P.t}{P.p ? ` · ${P.p}` : ""}</span>
                  </div>
                  <div className="leg-prop">
                    {sideChar(l.side)}{l.line} {D.cats[l.cat]}
                    {l.model && <span className="tag model">MODEL</span>}
                  </div>
                  <LegStats D={D} l={l} />
                </div>
                <div className="leg-right">
                  <b>{dec == null ? "—" : dec.toFixed(2)}</b>
                  {l.book && <span className="bk">{BOOKS[l.book] || l.book}</span>}
                  <button type="button" className="x" onClick={() => onRemove(l.k)}
                    aria-label={`Remove ${P.n}`}>✕</button>
                </div>
              </li>
            );
          })}
        </ul>
      )}

      {legs.length > 0 && (
        <footer>
          <div className="parlay-total">
            <span>Total odds</span>
            <b>{priced.length ? total.toFixed(2) : "—"}</b>
          </div>
          {priced.length > 0 && (
            <div className="parlay-sub">
              <span>{(100 / total).toFixed(1)}% implied</span>
              <span>$10 returns ${(10 * total).toFixed(2)}</span>
            </div>
          )}
          {unpriced > 0 && (
            <div className="parlay-warn">
              {unpriced === 1
                ? "1 leg has no book price and is not in the total."
                : `${unpriced} legs have no book price and are not in the total.`}
            </div>
          )}
        </footer>
      )}
    </aside>
  );
}
