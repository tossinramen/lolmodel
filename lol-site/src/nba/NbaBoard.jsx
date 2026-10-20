import { useCallback, useEffect, useMemo, useState } from "react";
import { calcRow, legKey, modelRows, normalize, prepareBoard } from "./lib/board";
import { usePersistentState } from "./lib/usePersistentState";
import { ASCENDING_FIRST, getColumns } from "./components/columns";
import { Check, Dropdown } from "./components/Dropdown";
import { FilterBar } from "./components/FilterBar";
import { MarketsPopover } from "./components/MarketsPopover";
import { Pager } from "./components/Pager";
import { ParlayBuilder } from "./components/ParlayBuilder";
import { PropTable } from "./components/PropTable";

// Fixed page size; the old picker was more clutter than the choice was worth.
const PER_PAGE = 100;

const HIDDEN_KEY = "nbaprops.colsHidden2";
// Columns that became hidden-by-default after people already had saved state;
// added to their hidden set once, on the upgrade to HIDDEN_KEY.
const NEWLY_HIDDEN = ["exp"];

export default function App() {
  const [board, setBoard] = useState(null);
  const [error, setError] = useState(null);
  useEffect(() => {
    fetch("/board.json", { cache: "no-store" })
      .then(res => {
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        return res.json();
      })
      .then(raw => setBoard(prepareBoard(raw)))
      .catch(setError);
  }, []);

  if (error) {
    return (
      <div className="empty">
        No data yet. Run <code>npm run update</code> (or <code>python update.py</code>) in this folder;
        the page reloads when it finishes.
      </div>
    );
  }
  if (!board) return <div className="empty">Loading board…</div>;
  return <Board D={board} />;
}

function downloadCsv(rows, columns, ctx, filename) {
  const cols = columns.filter(c => c.csv);
  const q = s => `"${String(s ?? "").replace(/"/g, '""')}"`;
  const lines = [cols.map(c => q(c.l)).join(","), ...rows.map(r => cols.map(c => q(c.csv(r, ctx))).join(","))];
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([lines.join("\n")], { type: "text/csv" }));
  a.download = filename;
  a.click();
  URL.revokeObjectURL(a.href);
}

function Board({ D }) {
  const columns = useMemo(() => getColumns(D), [D]);
  const firstDate = useMemo(() => (D.games.find(g => g.date >= D.meta.today) || D.games[0])?.date, [D]);

  const [side, setSide] = useState("over");
  const [query, setQuery] = useState("");
  const [savedCats, setCats] = usePersistentState("cats", Object.keys(D.cats));
  const cats = useMemo(() => savedCats.filter(c => c in D.cats), [savedCats, D]);
  const [games, setGames] = useState(() => D.games.filter(g => g.date === firstDate).map(g => g.id));
  const [alt, setAlt] = useState(false);
  const [all, setAll] = useState(D.bookRows.length === 0);
  const [legList, setLegList] = usePersistentState("parlay", []);
  const legs = useMemo(() => new Set(legList.map(l => l.k)), [legList]);
  const [parlayOpen, setParlayOpen] = useState(false);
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
    const v2 = read(HIDDEN_KEY);
    if (v2) return v2;
    const v1 = read("nbaprops.colsHidden");
    if (v1) return [...new Set([...v1, ...NEWLY_HIDDEN])];
    const legacyVisible = read("nbaprops.cols");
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
  }, [columns]);
  const [hiddenCols, setHiddenCols] = usePersistentState("colsHidden2", initialHidden);
  const [sort, setSort] = useState({ k: "score", dir: -1 });
  const per = PER_PAGE;
  const [page, setPage] = useState(0);
  const [openKey, setOpenKey] = useState(null);
  const [custom, setCustom] = useState({}); // row key -> user-entered line
  const [markets, setMarkets] = useState(null); // { row, rect }

  // Back to page 1 whenever the filters change.
  useEffect(() => setPage(0), [side, query, cats, games, alt, all]);

  const rows = useMemo(() => {
    const gameSet = new Set(games), catSet = new Set(cats);
    const anyGames = D.games.length > 0;
    let out = D.bookRows.filter(r => (alt || r.main) && catSet.has(r.cat) && (!anyGames || gameSet.has(r.game)));
    if (all) out = out.concat(modelRows(D, gameSet, cats));
    const q = normalize(query.trim());
    if (q) out = out.filter(r => D.nameKey[r.pid].includes(q));
    out = out
      .map(r => calcRow(D, r, side, custom[r.key]))
      // Over-only markets (alt ladders, FanDuel DD/TD) can't be bet as unders, and vice versa.
      .filter(r => r.model || r.c.best);
    const col = columns.find(c => c.k === sort.k) ?? columns[1];
    const ctx = { side };
    return out
      .map(r => [col.sort(r, ctx), r])
      .sort(([x], [y]) => (x == null ? (y == null ? 0 : 1) : y == null ? -1 : (x < y ? -1 : x > y ? 1 : 0) * sort.dir))
      .map(([, r]) => r);
  }, [D, columns, side, query, cats, games, alt, all, custom, sort]);

  const pages = Math.max(1, Math.ceil(rows.length / per));
  const pageNow = Math.min(page, pages - 1);
  const pageRows = rows.slice(pageNow * per, (pageNow + 1) * per);

  // After a custom line re-sorts the table, jump to wherever the open row landed.
  useEffect(() => {
    if (!openKey) return;
    const i = rows.findIndex(r => r.key === openKey);
    if (i >= 0) setPage(Math.floor(i / per));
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
  const ctx = { D, side, legs, custom, onAddLeg, onMarkets };

  return (
    <>
      <FilterBar D={D}
        f={{ side, query, cats, games, alt, all }}
        set={{ side: setSide, query: setQuery, cats: setCats, games: setGames, alt: setAlt, all: setAll }}
        count={`${rows.length}/${D.bookRows.length}`} />

      <div className="tools">
        <Dropdown value="▥ COLUMNS">
          {columns.filter(c => c.l).map(c => (
            <Check key={c.k} checked={!hiddenCols.includes(c.k)}
              onChange={on => setHiddenCols(h => (on ? h.filter(x => x !== c.k) : [...h, c.k]))}>
              {c.l}
            </Check>
          ))}
        </Dropdown>
        <button type="button" onClick={() => downloadCsv(rows, shown, ctx, `nba-props-${side}-${D.meta.today}.csv`)}>
          ⤓ EXPORT
        </button>
        <button type="button" className={parlayOpen ? "on" : ""} onClick={() => setParlayOpen(x => !x)}>
          ⊕ PARLAY{legList.length ? ` (${legList.length})` : ""}
        </button>
      </div>

      <PropTable D={D} rows={pageRows} columns={shown} ctx={ctx} sort={sort} onSort={onSort}
        openKey={openKey} onOpen={k => setOpenKey(o => (o === k ? null : k))} onLine={onLine}
        onScroll={markets ? closeMarkets : undefined}
        emptyText={`No props match these filters.${D.games.length && !games.length ? " Pick a game." : ""}`} />

      <Pager page={pageNow} pages={pages} per={per} total={rows.length}
        onPage={p => { setPage(p); document.querySelector(".wrap")?.scrollTo(0, 0); }} />

      {markets && <MarketsPopover row={markets.row} rect={markets.rect} side={side} onClose={closeMarkets} />}
      {parlayOpen && (
        <ParlayBuilder D={D} legs={legList} onRemove={onRemoveLeg}
          onClear={() => setLegList([])} onClose={() => setParlayOpen(false)} />
      )}
    </>
  );
}
