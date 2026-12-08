import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { calcRow, legKey, modelRows, normalize, prepareBoard } from "./lib/board";
import { decimalOdds } from "./lib/format";
import { usePersistentState } from "./lib/usePersistentState";
import { ASCENDING_FIRST, getColumns, scoreOf } from "./components/columns";
import { FilterBar } from "./components/FilterBar";
import { MarketsPopover } from "./components/MarketsPopover";
import { ParlayBuilder } from "./components/ParlayBuilder";
import { ModelParlays } from "./components/ModelParlays";
import { ScoreInfo } from "./components/ScoreInfo";
import { PlayerPanel } from "./components/PlayerPanel";
import { PlayerPage } from "./components/PlayerPage";
import { InjuryPanel } from "./components/InjuryPanel";
import { H2HPanel } from "./components/H2HPanel";
import { PropTable } from "./components/PropTable";
import { SimsPanel, useSimGames, useSimIndex, useSimMinutes, useSimsUnlocked } from "./components/SimsPanel";

// Rows are revealed a chunk at a time as you scroll, rather than paged.
const CHUNK = 100;
// How close to the bottom (px) before the next chunk is appended.
const LOAD_AHEAD = 700;

// Prefixed per sport (D.sp.store) - "" for NBA, so its saved state is untouched.
const hiddenKey = store => `nbaprops.${store}colsHidden2`;
// Columns that became hidden-by-default after people already had saved state;
// added to their hidden set once, on the upgrade to hiddenKey().
const NEWLY_HIDDEN = ["exp"];

export default function App({ src = "/board.json" }) {
  const [board, setBoard] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    fetch(src, { cache: "no-store" })
      .then(res => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then(raw => setBoard(prepareBoard(raw)))
      .catch(setError);
  }, [src]);

  if (error) {
    return (
      <div className="empty">
        No board yet. Run the daily update for this sport (see its README); the page
        reloads when it finishes.
      </div>
    );
  }
  if (!board) return <div className="empty">Loading board…</div>;
  return <Board D={board} />;
}

function Board({ D }) {
  const columns = useMemo(() => getColumns(D), [D]);
  const firstDate = useMemo(() => (D.games.find(g => g.date >= D.meta.today) || D.games[0])?.date, [D]);

  const [side, setSide] = useState("both");   // "both": each prop shows its better-scoring side
  const [query, setQuery] = useState("");
  const searchRef = useRef(null);

  // Start typing anywhere and it lands in the search box, as on the draft
  // page: only the first keystroke needs catching, since once the box has focus
  // the browser types into it natively. Space is left alone so it still
  // scrolls, modifier chords pass through, and Escape clears.
  useEffect(() => {
    const onKey = e => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const el = document.activeElement;
      const inField = !!el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" ||
        el.tagName === "SELECT" || el.isContentEditable);
      if (e.key === "Escape") {
        if (el === searchRef.current) { setQuery(""); searchRef.current.blur(); }
        else if (!inField) setQuery("");
        return;
      }
      if (inField) return;
      if (e.key === "Backspace") {
        e.preventDefault();
        searchRef.current?.focus();
        setQuery(q => q.slice(0, -1));
        return;
      }
      if (e.key.length === 1 && e.key !== " ") {
        e.preventDefault();
        searchRef.current?.focus();
        setQuery(q => q + e.key);
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  const store = D.sp.store;
  const [savedCats, setCats] = usePersistentState(`${store}cats`, Object.keys(D.cats));
  const cats = useMemo(() => savedCats.filter(c => c in D.cats), [savedCats, D]);
  // NBA defaults to the next day with games; NFL to the whole week, since a
  // week of football is one slate rather than a game every night.
  const [games, setGames] = useState(() => D.games
    .filter(g => D.sp.sport === "nfl" || g.date === firstDate).map(g => g.id));
  const [alt, setAlt] = useState(false);
  // decimal odds range for the shown side's best price; blank = no limit
  const [minOdds, setMinOdds] = useState("");
  const [maxOdds, setMaxOdds] = useState("");
  const [all, setAll] = useState(D.bookRows.length === 0);
  const [legList, setLegList] = usePersistentState(`${store}parlay`, []);
  const legs = useMemo(() => new Set(legList.map(l => l.k)), [legList]);
  const [parlayOpen, setParlayOpen] = useState(false);
  const [mpOpen, setMpOpen] = useState(false);
  const [scoreInfo, setScoreInfo] = useState(false);
  const [injOpen, setInjOpen] = useState(false);
  // NFL: this week's game sims, or a finished week's (null = closed)
  const [simMode, setSimMode] = useState(null);
  const simsUnlocked = useSimsUnlocked(D.sp.sport);
  const sim = useSimIndex(simsUnlocked, D.sp.sport);
  const simMin = useSimMinutes(simsUnlocked && D.sp.sport === "nba", D.sp.sport);
  const simGames = useSimGames(simsUnlocked && D.sp.sport === "nba", D.sp.sport);
  const [h2h, setH2H] = useState(null);
  const injCount = useMemo(() => (D.injury_games || [])
    .reduce((a, g) => a + Object.values(g.teams).reduce((b, t) => b + t.length, 0), 0), [D]);
  const [mpTarget, setMpTarget] = useState(2);
  const [mpLegs, setMpLegs] = useState(3);
  // Stored as the HIDDEN set rather than the visible one: a column that appears
  // later (a newly added season, say) is then shown by default, instead of being
  // silently dropped because it was missing from a visible-list saved before it
  // existed. Migrates once from the old `cols` key so prior choices survive.
  const initialHidden = useMemo(() => {
    const byDefault = () => columns.filter(c => c.hidden).map(c => c.k);
    const read = k => {
      try {
        const raw = localStorage.getItem(k);
        return raw ? JSON.parse(raw) : null;
      } catch { return null; }      // storage blocked
    };
    // v2 is current. Older states are upgraded once rather than reset, so a
    // column newly hidden by default (Exp) actually takes effect for people
    // who already have a saved state, without discarding their own choices.
    const v2 = read(hiddenKey(store));
    if (v2) return v2;
    const v1 = read(`nbaprops.${store}colsHidden`);
    if (v1) return [...new Set([...v1, ...NEWLY_HIDDEN])];
    const legacyVisible = read(`nbaprops.${store}cols`);
    if (legacyVisible) {
      const wasVisible = new Set(legacyVisible);
      // Only carry over hides for keys that old list could have known about.
      // The season columns were re-keyed ("sLast"/"sCur" -> "s:<label>") when
      // they became one-per-season, so they are absent from every saved list
      // and must not be inferred as hidden - otherwise upgrading wipes them.
      return [...new Set([
        ...columns.filter(c => c.l && !c.k.startsWith("s:") && !wasVisible.has(c.k)).map(c => c.k),
        ...NEWLY_HIDDEN,
      ])];
    }
    return byDefault();
  }, [columns, store]);
  const [hiddenCols, setHiddenCols] = usePersistentState(`${store}colsHidden2`, initialHidden);
  const [sort, setSort] = useState({ k: "score", dir: -1 });
  const [visible, setVisible] = useState(CHUNK);
  const [openKey, setOpenKey] = useState(null);
  const [custom, setCustom] = useState({}); // row key -> user-entered line
  const [markets, setMarkets] = useState(null); // { row, rect }

  // Back to page 1 whenever the filters change.
  useEffect(() => setVisible(CHUNK), [side, query, cats, games, alt, all, sort, minOdds, maxOdds]);

  const rows = useMemo(() => {
    const gameSet = new Set(games), catSet = new Set(cats);
    const anyGames = D.games.length > 0;
    let out = D.bookRows.filter(r => (alt || r.main) && catSet.has(r.cat) && (!anyGames || gameSet.has(r.game)));
    if (all) out = out.concat(modelRows(D, gameSet, cats));
    const q = normalize(query.trim());
    if (q) out = out.filter(r => D.searchKey[r.pid].includes(q));
    const ctx = { side, sim };
    // Over-only markets (alt ladders, FanDuel DD/TD) can't be bet as unders, and vice versa.
    const ok = r => r.model || r.c.best;
    out = side === "both"
      // each prop on its better-scoring side (over or under) until one side is picked
      ? out.flatMap(r => {
          const sides = ["over", "under"].map(s => ({ ...calcRow(D, r, s, custom[r.key]), side: s })).filter(ok);
          if (!sides.length) return [];
          return [sides.reduce((a, b) => ((scoreOf(b, ctx) ?? -1) > (scoreOf(a, ctx) ?? -1) ? b : a))];
        })
      : out.map(r => calcRow(D, r, side, custom[r.key])).filter(ok);
    const lo = parseFloat(minOdds), hi = parseFloat(maxOdds);
    if (lo > 1 || hi > 1) {
      out = out.filter(r => {
        const d = decimalOdds(r.c.best?.o);
        return d != null && !(lo > 1 && d < lo) && !(hi > 1 && d > hi);
      });
    }
    const col = columns.find(c => c.k === sort.k) ?? columns[1];
    return out
      .map(r => [col.sort(r, ctx), r])
      .sort(([x], [y]) => (x == null ? (y == null ? 0 : 1) : y == null ? -1 : (x < y ? -1 : x > y ? 1 : 0) * sort.dir))
      .map(([, r]) => r);
  }, [D, columns, side, query, cats, games, alt, all, custom, sort, sim, minOdds, maxOdds]);

  const pageRows = rows.slice(0, visible);

  // The open popup follows its row through re-sorts and custom lines, and
  // survives a filter change that drops the row off the table - it closes
  // only from its X.
  const lastOpen = useRef(null);
  const [openSide, setOpenSide] = useState(null);       // side for a row opened from Top Picks
  const openRow = useMemo(() => {
    if (!openKey) return (lastOpen.current = null);
    let r = rows.find(x => x.key === openKey);
    if (!r) {                                            // opened from Top Picks: may be filtered off the table
      const raw = D.bookRows.find(x => x.key === openKey);
      if (raw) r = { ...calcRow(D, raw, openSide || side), side: openSide || side };
    }
    if (r) lastOpen.current = r;
    return lastOpen.current && lastOpen.current.key === openKey ? lastOpen.current : null;
  }, [rows, openKey, D, openSide, side]);

  // Append the next chunk as the bottom comes into view, and close any open
  // markets popover - it is anchored to a row that has just moved.
  const onScroll = e => {
    if (markets) closeMarkets();
    const el = e.currentTarget;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < LOAD_AHEAD) {
      setVisible(v => (v < rows.length ? v + CHUNK : v));
    }
  };

  // After a custom line re-sorts the table, make sure the open row is still
  // within the revealed range instead of falling past the end of it.
  useEffect(() => {
    if (!openKey) return;
    const i = rows.findIndex(r => r.key === openKey);
    if (i >= 0) setVisible(v => (i >= v ? i + CHUNK : v));
  }, [custom]);

  // Legs snapshot what was on screen when they were added, so they survive
  // filter changes and an over/under flip - a leg is one specific bet.
  const onAddLeg = useCallback((r, sideNow) => {
    const k = legKey(r, sideNow);
    setLegList(list => {
      if (list.some(l => l.k === k)) return list.filter(l => l.k !== k);
      return [...list, {
        k, pid: r.pid, cat: r.cat, line: r.c.L, side: sideNow,
        game: r.game, opp: r.opp, model: !!r.model,
        book: r.c.best?.b ?? null, american: r.c.best?.o ?? null,
        score: r.c.score, proj: r.c.proj,
        l5avg: r.c.l5avg, l10avg: r.c.l10avg, l10: r.c.l10, rank: r.c.rank,
      }];
    });
    setParlayOpen(true);
  }, [setLegList]);
  const onRemoveLeg = useCallback(k => setLegList(list => list.filter(l => l.k !== k)), [setLegList]);
  const onMarkets = useCallback((row, rect) => setMarkets({ row, rect }), []);
  const closeMarkets = useCallback(() => setMarkets(null), []);
  const onSort = k => setSort(s => (s.k === k ? { k, dir: -s.dir } : { k, dir: ASCENDING_FIRST.has(k) ? 1 : -1 }));
  const onLine = (key, x) => setCustom(c => {
    const next = { ...c };
    if (x == null) delete next[key];
    else next[key] = x;
    return next;
  });

  // Columns with no header (the parlay + button) are not in the COLUMNS menu,
  // so they must stay visible whatever a saved hidden-set happens to contain.
  const shown = columns.filter(c => !c.l || !hiddenCols.includes(c.k));
  const ctx = { D, side, sim, legs, custom, onAddLeg, onMarkets,
                onScoreInfo: () => setScoreInfo(true),
                onMatchup: r => setOpenKey(r.key),
                onH2H: r => setH2H(r) };

  return (
    <>
      <FilterBar D={D}
        f={{ side, query, cats, games, alt, all, minOdds, maxOdds }}
        set={{ side: setSide, query: setQuery, cats: setCats, games: setGames, alt: setAlt, all: setAll,
               minOdds: setMinOdds, maxOdds: setMaxOdds }}
        searchRef={searchRef}
        count={`${rows.length}/${D.bookRows.length}`}
        cols={{ all: columns, hidden: hiddenCols, setHidden: setHiddenCols, shownCount: shown.length }}
        parlay={{ open: parlayOpen, setOpen: setParlayOpen, count: legList.length }}
        modelParlays={{ open: mpOpen, setOpen: setMpOpen }}
        injuries={{ open: injOpen, setOpen: setInjOpen, count: injCount }}
        sims={{ mode: simMode, setMode: setSimMode }} />

      <PropTable rows={pageRows} columns={shown} ctx={ctx} sort={sort} onSort={onSort}
        openKey={openKey} onOpen={setOpenKey}
        onScroll={onScroll}
        emptyText={`No props match these filters.${D.games.length && !games.length ? " Pick a game." : ""}`} />


      {markets && <MarketsPopover row={markets.row} rect={markets.rect} side={markets.row.side || side} onClose={closeMarkets} />}
      {scoreInfo && <ScoreInfo onClose={() => setScoreInfo(false)} />}
      {injOpen && <InjuryPanel D={D} onClose={() => setInjOpen(false)} />}
      {simMode && <SimsPanel key={simMode} mode={simMode} sport={D.sp.sport} onClose={() => setSimMode(null)}
        board={{ D, columns: shown, ctx, onOpenPlayer: (key, sd) => { setOpenSide(sd); setOpenKey(key); } }} />}
      {h2h && <H2HPanel D={D} row={h2h} onClose={() => setH2H(null)} />}
      {openRow && D.sp.sport === "nba" && (
        <PlayerPage key={openRow.key} D={D} row={openRow} side={openRow.side || side} sim={sim} simMin={simMin} simGames={simGames}
          onClose={() => setOpenKey(null)} />
      )}
      {openRow && D.sp.sport !== "nba" && (
        <PlayerPanel D={D} row={openRow} side={openRow.side || side} hasCustom={openRow.key in custom}
          onLine={x => onLine(openRow.key, x)} onClose={() => setOpenKey(null)} />
      )}
      {mpOpen && (
        <ModelParlays D={D} games={games} target={mpTarget} setTarget={setMpTarget}
          legs={mpLegs} setLegs={setMpLegs} onClose={() => setMpOpen(false)} />
      )}
      {parlayOpen && (
        <ParlayBuilder D={D} legs={legList} onRemove={onRemoveLeg}
          onClear={() => setLegList([])} onClose={() => setParlayOpen(false)} />
      )}
    </>
  );
}
