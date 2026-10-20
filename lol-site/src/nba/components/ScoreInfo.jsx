import { useDraggable } from "../lib/useDraggable";

/** What the Score column actually measures - including what it gets wrong. */
export function ScoreInfo({ onClose }) {
  const drag = useDraggable();
  return (
    <aside className="parlay info" ref={drag.ref} style={drag.style}
      role="dialog" aria-label="How Score is determined">
      <header onMouseDown={drag.onMouseDown}>
        <b>HOW SCORE IS DETERMINED</b>
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
      </header>
      <div className="info-body">
        <p>
          A 0-100 blend of how often this player has already cleared this line, how
          the opponent defends the position, and how far the projection sits from
          the line. It is a <b>ranking</b>, not a probability.
        </p>
        <table className="info-tbl">
          <tbody>
            <tr><td>Last season hit rate</td><td>10%</td></tr>
            <tr><td>This season hit rate</td><td>15%</td></tr>
            <tr><td>Hit rate vs this opponent</td><td>10%</td></tr>
            <tr><td>Last 5 games</td><td>20%</td></tr>
            <tr><td>Last 10 games</td><td>20%</td></tr>
            <tr><td>Last 20 games</td><td>15%</td></tr>
            <tr><td>Opponent defence vs position</td><td>10%</td></tr>
            <tr><td>Projection vs the line</td><td>10%</td></tr>
          </tbody>
        </table>
        <p className="dim">
          Each hit rate counts for less when it rests on few games, and the
          projection is a recency-weighted average of the last 30 nudged by what
          this opponent allows to the position.
        </p>
      </div>
    </aside>
  );
}
