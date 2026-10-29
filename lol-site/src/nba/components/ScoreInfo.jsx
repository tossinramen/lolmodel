import { useDraggable } from "../lib/useDraggable";

/** What the Score column measures (columns.jsx scoreOf + lib/board.js calcRow) - including what it gets wrong. */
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
          A 0-100 ranking. Most of it is the <b>game sims</b>: the share of 5,000 simulated games
          in which this line goes this way (the Sim column). The rest is how often he has already
          cleared it - mostly in recent games - plus the matchup and his recent average.
        </p>
        <table className="info-tbl">
          <tbody>
            <tr><td><b>Sims' chance for this side</b></td><td><b>70%</b></td></tr>
            <tr><td>This season hit rate</td><td>7.5%</td></tr>
            <tr><td>Last 5 games</td><td>6%</td></tr>
            <tr><td>Last 10 games</td><td>4.5%</td></tr>
            <tr><td>Last 20 games</td><td>3%</td></tr>
            <tr><td>Opponent defence vs position</td><td>3%</td></tr>
            <tr><td>Recent average vs the line</td><td>3%</td></tr>
            <tr><td>Last season hit rate</td><td>1.5%</td></tr>
            <tr><td>Hit rate vs this opponent</td><td>1.5%</td></tr>
          </tbody>
        </table>
        <p className="dim">
          Hit rates count for less when they rest on few games (this season's reaches full weight
          after 10). A line with no sim (a player not in tonight's sims) is scored on the other
          parts alone. Until you pick OVER or UNDER, each prop shows whichever side scores higher.
        </p>
      </div>
    </aside>
  );
}
