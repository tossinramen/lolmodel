import { dateLabel } from "../lib/format";
import { Check, Dropdown } from "./Dropdown";

function Toggle({ checked, onChange, title, children }) {
  return (
    <label className="toggle" title={title}>
      <input type="checkbox" checked={checked} onChange={e => onChange(e.target.checked)} />
      <i />
      {children}
    </label>
  );
}

const toggleIn = (list, item, on) => (on ? [...list, item] : list.filter(x => x !== item));

export function FilterBar({ D, f, set, count, cols, parlay, modelParlays, injuries, sims, searchRef }) {
  const byDate = [];
  for (const g of D.games) {
    if (byDate.at(-1)?.date !== g.date) byDate.push({ date: g.date, games: [] });
    byDate.at(-1).games.push(g);
  }
  return (
    <header className="bar">
      <div className="seg" role="group" aria-label="Side">
        {["over", "under"].map(s => (
          // shows both sides until one is picked; clicking the picked side again goes back to both
          <button key={s} type="button" className={f.side === s ? "on" : ""} onClick={() => set.side(f.side === s ? "both" : s)}>
            {s.toUpperCase()}
          </button>
        ))}
      </div>

      <input ref={searchRef} className="field" placeholder="Search player or team" autoComplete="off"
        value={f.query} onChange={e => set.query(e.target.value)} />

      <Dropdown label="Categories" value={`${f.cats.length} selected`}>
        <div className="acts">
          <button type="button" className="linkbtn" onClick={() => set.cats(Object.keys(D.cats))}>All</button>
          <button type="button" className="linkbtn" onClick={() => set.cats([])}>None</button>
        </div>
        {Object.entries(D.cats).map(([k, label]) => (
          <Check key={k} checked={f.cats.includes(k)} onChange={on => set.cats(toggleIn(f.cats, k, on))}>{label}</Check>
        ))}
      </Dropdown>

      <Dropdown label="Games" value={D.games.length ? `${f.games.length} selected` : "none scheduled"}>
        {D.games.length ? (
          <>
            <div className="acts">
              <button type="button" className="linkbtn" onClick={() => set.games(D.games.map(g => g.id))}>All</button>
              <button type="button" className="linkbtn" onClick={() => set.games([])}>None</button>
            </div>
            {byDate.map(day => (
              <div key={day.date}>
                <div className="grp">
                  <span>{dateLabel(day.date)}</span>
                  <button type="button" className="linkbtn" onClick={() => set.games(day.games.map(g => g.id))}>only this day</button>
                </div>
                {day.games.map(g => (
                  <Check key={g.id} checked={f.games.includes(g.id)} hint={g.time}
                    onChange={on => set.games(toggleIn(f.games, g.id, on))}>
                    {g.away} @ {g.home}
                  </Check>
                ))}
              </div>
            ))}
          </>
        ) : (
          <div className="grp">No upcoming games in the schedule.</div>
        )}
      </Dropdown>

      <Dropdown label="Columns" value={`${cols.shownCount} shown`}>
        {cols.all.filter(c => c.l).map(c => (
          <Check key={c.k} checked={!cols.hidden.includes(c.k)}
            onChange={on => cols.setHidden(h => (on ? h.filter(x => x !== c.k) : [...h, c.k]))}>
            {c.l}
          </Check>
        ))}
      </Dropdown>

      <button type="button" className={`injbtn${injuries.open ? " on" : ""}`}
        onClick={() => injuries.setOpen(x => !x)}>
        INJURIES{injuries.count ? ` (${injuries.count})` : ""}
      </button>

      {sims && (
        <>
          <button type="button" className={`simbtn${sims.mode === "week" ? " on" : ""}`}
            onClick={() => sims.setMode(m => (m === "week" ? null : "week"))}
            title="This week's games, each played 5,000 times: win odds, score ranges, the typical game, player ranges">
            ▶ GAME SIMS
          </button>
          <button type="button" className={`simbtn past${sims.mode === "past" ? " on" : ""}`}
            onClick={() => sims.setMode(m => (m === "past" ? null : "past"))}
            title="Pick a finished week: its sims (from data before kickoff) next to what actually happened">
            ◷ PAST SIMS
          </button>
          {D.sp.sport === "nba" && (
            <button type="button" className={`simbtn top${sims.mode === "top" ? " on" : ""}`}
              onClick={() => sims.setMode(m => (m === "top" ? null : "top"))}
              title="The day's strongest sim calls in tiers (Locks, Strong, Leans) - one per player, points/rebounds/assists only - and how past days did">
              ★ TOP PICKS
            </button>
          )}
        </>
      )}

      <Toggle checked={f.alt} onChange={set.alt}>Show Alt Lines</Toggle>
      <span className="oddsrange" title="Only show props whose best price is in this range (decimal odds, e.g. 1.30 to 1.60). Leave blank for no limit.">
        Odds
        <input type="number" inputMode="decimal" step="0.05" min="1" placeholder="min" aria-label="Minimum odds"
          value={f.minOdds} onChange={e => set.minOdds(e.target.value)} />
        –
        <input type="number" inputMode="decimal" step="0.05" min="1" placeholder="max" aria-label="Maximum odds"
          value={f.maxOdds} onChange={e => set.maxOdds(e.target.value)} />
      </span>
      <Toggle checked={f.all} onChange={set.all}
        title="Add every rostered player in the selected games, using a model line where no book has one">
        All Players
      </Toggle>
      <span className="count">{count}</span>
      <button type="button" className={`barbtn${modelParlays.open ? " on" : ""}`}
        onClick={() => modelParlays.setOpen(x => !x)}>
        ◈ MODEL PARLAYS
      </button>
      <button type="button" className={`barbtn${parlay.open ? " on" : ""}`}
        onClick={() => parlay.setOpen(x => !x)}>
        ⊕ PARLAY{parlay.count ? ` (${parlay.count})` : ""}
      </button>
    </header>
  );
}
