import { useDraggable } from "../lib/useDraggable";

/** Out / doubtful read red; questionable and game-time calls read yellow. */
export const injTone = status => {
  const s = (status || "").toLowerCase();
  return s.startsWith("out") || s.startsWith("doubt") || s.startsWith("susp") ? "r"
    : s.startsWith("prob") ? "g" : "y";
};

export function InjuryList({ rows }) {
  if (!rows.length) return <p className="dim inj-none">No injuries reported.</p>;
  return (
    <ul className="inj-list">
      {rows.map(r => (
        <li key={r.n}>
          <span className={`inj-chip ${injTone(r.status)}`}>{r.status}</span>
          <span className="slot">{r.pos}</span>
          <b>{r.n}</b>
          {r.injury && <span className="dim">{r.injury}</span>}
        </li>
      ))}
    </ul>
  );
}

/** One game's injuries, both teams side by side. */
export function GameInjuries({ game }) {
  return (
    <div className="inj-game">
      <div className="inj-game-head">
        <b>{game.away} @ {game.home}</b>
        <span className="dim">{game.time}</span>
      </div>
      <div className="inj-cols">
        {[game.away, game.home].map(t => (
          <div key={t} className="inj-col">
            <div className="grp">{t}</div>
            <InjuryList rows={game.teams[t] || []} />
          </div>
        ))}
      </div>
    </div>
  );
}

export function InjuryPanel({ D, onClose }) {
  const drag = useDraggable();
  const games = D.injury_games || [];
  return (
    <aside className="parlay modal injuries" ref={drag.ref} style={drag.style}
      role="dialog" aria-label="Today's injuries">
      <header onMouseDown={drag.onMouseDown}>
        <b>{D.sp.sport === "nfl" ? "THIS WEEK'S INJURIES" : "TODAY'S INJURIES"}</b>
        <span className="dim">from the {D.sp.injurySource}</span>
        <button type="button" className="x" onClick={onClose} aria-label="Close">✕</button>
      </header>
      <div className="mt-body">
        {games.length === 0
          ? <p className="dim">No injury report posted for these games yet.</p>
          : games.map(g => <GameInjuries key={`${g.away}${g.home}`} game={g} />)}
      </div>
    </aside>
  );
}
