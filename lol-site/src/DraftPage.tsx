import { useState, useEffect, useMemo, useRef } from 'react';
import {
  API, PLACEHOLDER, GOLD_ICON, ROLE_LABELS, ROLE_KEYS,
  C, normChamp,
} from './shared.ts';
import type { Champion, SlotInfo } from './shared.ts';
import UnitsStrip from './UnitsStrip';

type SlotType = 'bluePick' | 'redPick' | 'blueBan' | 'redBan';

type SlotRef = { type: SlotType; idx: number };

type SlotStats = {
  blue: SlotInfo[];
  red: SlotInfo[];
  laneSource?: { patch?: string | null; tier?: string | null; scraped_at?: string | null };
};

// What a drag started from: an already-placed champ (rearrange) or the pool.
type DragSrc =
  | { from: 'slot'; type: SlotType; idx: number; champ: Champion }
  | { from: 'pool'; champ: Champion };


const PICK_ORDER: Array<['blue' | 'red', number]> = [
  ['blue', 0], ['red', 0], ['red', 1], ['blue', 1], ['blue', 2],
  ['red', 2], ['red', 3], ['blue', 3], ['blue', 4], ['red', 4],
];

const EMPTY_SLOTS: SlotInfo[] = [{}, {}, {}, {}, {}];

function TeamSelect({
  side, value, teams, onSelect, online,
}: {
  side: 'blue' | 'red';
  value: string;
  teams: string[];
  onSelect: (team: string) => void;
  online: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const wrapRef = useRef<HTMLDivElement | null>(null);
  const isBlue = side === 'blue';
  const accent = isBlue ? C.blueBright : C.redBright;
  const deep = isBlue ? C.blueDeep : C.redDeep;

  useEffect(() => {
    const close = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
        setQuery('');
      }
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, []);

  const filtered = teams.filter((t) => t.toLowerCase().includes(query.toLowerCase()));

  return (
    <div ref={wrapRef} style={{ position: 'relative', width: '100%' }}>
      <div
        onClick={() => online && setOpen(!open)}
        style={{
          display: 'flex', alignItems: 'center', justifyContent: 'space-between',
          padding: '9px 14px', backgroundColor: C.bgSlot,
          border: `1px solid ${value ? deep : C.border}`,
          borderBottom: open ? `1px solid ${C.gold}` : `1px solid ${value ? deep : C.border}`,
          borderRadius: '2px', cursor: online ? 'pointer' : 'default',
          boxShadow: value ? `inset 0 0 12px ${isBlue ? 'rgba(10,150,170,0.12)' : 'rgba(200,64,59,0.12)'}` : 'none',
          transition: 'border-color 0.2s',
        }}
      >
        <span style={{
          fontSize: '12px', fontWeight: value ? 700 : 400,
          letterSpacing: value ? '1.5px' : '0.5px',
          color: value ? C.goldBright : C.textDim,
          fontFamily: value ? 'Georgia, serif' : 'inherit',
          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        }}>
          {value || (online ? 'SELECT TEAM' : 'MODEL OFFLINE')}
        </span>
        <span style={{ color: value ? accent : C.gold, fontSize: '9px', transform: open ? 'rotate(180deg)' : 'none', transition: 'transform 0.2s', marginLeft: '8px', flexShrink: 0 }}>▼</span>
      </div>

      {open && (
        <div style={{ position: 'absolute', top: 'calc(100% + 4px)', left: 0, right: 0, zIndex: 50, backgroundColor: C.bgPanel, border: `1px solid ${C.gold}55`, borderRadius: '2px', boxShadow: '0 8px 24px rgba(0,0,0,0.7)', overflow: 'hidden' }}>
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search teams..."
            style={{ width: '100%', boxSizing: 'border-box', padding: '8px 12px', backgroundColor: C.bgSlot, border: 'none', borderBottom: `1px solid ${C.border}`, color: C.goldBright, fontSize: '12px', outline: 'none' }}
          />
          <div className="no-scrollbar" style={{ maxHeight: '240px', overflowY: 'auto' }}>
            {value && (
              <div
                onClick={() => { onSelect(''); setOpen(false); setQuery(''); }}
                className="team-option"
                style={{ padding: '8px 14px', fontSize: '11px', color: C.textDim, cursor: 'pointer', letterSpacing: '1px', borderBottom: `1px solid ${C.border}` }}
              >
                ✕ CLEAR SELECTION
              </div>
            )}
            {filtered.length === 0 && (
              <div style={{ padding: '12px 14px', fontSize: '11px', color: C.textDim, letterSpacing: '1px' }}>NO TEAMS FOUND</div>
            )}
            {filtered.map((t) => (
              <div
                key={t}
                className="team-option"
                onClick={() => { onSelect(t); setOpen(false); setQuery(''); }}
                style={{ padding: '9px 14px', fontSize: '12px', letterSpacing: '0.5px', color: t === value ? C.gold : C.textMid, backgroundColor: t === value ? `${deep}66` : 'transparent', cursor: 'pointer', display: 'flex', alignItems: 'center', gap: '10px' }}
              >
                <span style={{ width: '3px', height: '14px', backgroundColor: t === value ? accent : 'transparent', flexShrink: 0 }} />
                {t}
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}

function WinBar({
  prob, leftLabel, rightLabel, centerLabel, dim,
}: {
  prob: number;
  leftLabel: string;
  rightLabel: string;
  centerLabel?: string;
  dim?: boolean;
}) {
  return (
    <div style={{ width: '100%', height: '36px', display: 'flex', position: 'relative', fontSize: '12px', fontWeight: 700, letterSpacing: '1.5px', borderBottom: `1px solid ${C.border}`, opacity: dim ? 0.45 : 1, transition: 'opacity 0.3s' }}>
      <div style={{ width: `${prob}%`, background: `linear-gradient(90deg, #0a3242, ${C.blue})`, display: 'flex', alignItems: 'center', paddingLeft: '20px', transition: 'width 0.5s ease-out', color: '#cdfafa', whiteSpace: 'nowrap', overflow: 'hidden' }}>
        {leftLabel}&nbsp;<span style={{ color: '#fff' }}>{prob.toFixed(1)}%</span>
      </div>
      <div style={{ width: `${100 - prob}%`, background: `linear-gradient(270deg, #3c1214, ${C.red})`, display: 'flex', alignItems: 'center', justifyContent: 'flex-end', paddingRight: '20px', transition: 'width 0.5s ease-out', color: '#ffd9dc', whiteSpace: 'nowrap', overflow: 'hidden' }}>
        <span style={{ color: '#fff' }}>{(100 - prob).toFixed(1)}%</span>&nbsp;{rightLabel}
      </div>
      {centerLabel && (
        <div style={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', pointerEvents: 'none' }}>
          <span style={{ fontSize: '9px', letterSpacing: '3px', fontWeight: 600, color: 'rgba(255,255,255,0.5)', textShadow: '0 1px 3px rgba(0,0,0,0.55)' }}>
            {centerLabel}
          </span>
        </div>
      )}
      <div style={{ position: 'absolute', left: `${prob}%`, top: 0, bottom: 0, width: '2px', backgroundColor: C.gold, transition: 'left 0.5s ease-out' }} />
    </div>
  );
}

export default function DraftPage({ active }: { active: boolean }) {
  const [gameVersion, setGameVersion] = useState<string>('');
  const [champions, setChampions] = useState<Champion[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [selectedRole, setSelectedRole] = useState<string>('All');
  const [selectedChamp, setSelectedChamp] = useState<Champion | null>(null);
  
  const [targetSlot, setTargetSlot] = useState<{ type: SlotType; idx: number } | null>(null);

  const [bluePicks, setBluePicks] = useState<(Champion | null)[]>([null, null, null, null, null]);
  const [redPicks, setRedPicks] = useState<(Champion | null)[]>([null, null, null, null, null]);
  const [blueBans, setBlueBans] = useState<(Champion | null)[]>([null, null, null, null, null]);
  const [redBans, setRedBans] = useState<(Champion | null)[]>([null, null, null, null, null]);

  const [teamList, setTeamList] = useState<string[]>([]);
  const [blueTeam, setBlueTeam] = useState<string>('');
  const [redTeam, setRedTeam] = useState<string>('');
  const [bluePlayers, setBluePlayers] = useState<string[]>(['', '', '', '', '']);
  const [redPlayers, setRedPlayers] = useState<string[]>(['', '', '', '', '']);

  // series state before this game (the draft model uses it); swapped with the sides
  const [gameNum, setGameNum] = useState<number>(1);
  const [blueWins, setBlueWins] = useState<number>(0);
  const [redWins, setRedWins] = useState<number>(0);
  const [probDraft, setProbDraft] = useState<number | null>(null);   // LightGBM, draft only
  // Regression extras: expected game duration (minutes) and expected kills
  const [expDuration, setExpDuration] = useState<number | null>(null);
  // the latest retrain's backtest: draft only vs draft + team (lol-site/public/lol_model_stats.json)
  type BtRow = { acc: number; auc: number; logloss: number };
  const [modelStats, setModelStats] = useState<{ year: number; games: number; draft_only: BtRow; draft_team: BtRow } | null>(null);
  useEffect(() => {
    fetch('/lol_model_stats.json', { cache: 'no-store' })
      .then(r => (r.ok ? r.json() : null))
      .then(setModelStats)
      .catch(() => setModelStats(null));
  }, []);
  const [expKills, setExpKills] = useState<{ total: number; blue?: number | null; red?: number | null } | null>(null);
  const [slotStats, setSlotStats] = useState<SlotStats>({ blue: EMPTY_SLOTS, red: EMPTY_SLOTS });
  const [rolesMap, setRolesMap] = useState<Record<string, string>>({});
  const [modelOnline, setModelOnline] = useState<boolean>(false);
  const debounceRef = useRef<number | null>(null);
  const searchRef = useRef<HTMLInputElement | null>(null);

  // Drag-to-rearrange state. `dragSrc` is what is in flight; `dragOver` is the
  // slot under the cursor, kept separately so it can be highlighted.
  const [dragSrc, setDragSrc] = useState<DragSrc | null>(null);
  const [dragOver, setDragOver] = useState<SlotRef | null>(null);

  useEffect(() => {
    fetch('https://ddragon.leagueoflegends.com/api/versions.json')
      .then((res) => res.json())
      .then((versions) => {
        const latest = versions[0];
        setGameVersion(latest);
        return fetch(`https://ddragon.leagueoflegends.com/cdn/${latest}/data/en_US/champion.json`);
      })
      .then((res) => res.json())
      .then((data) => {
        // Data Dragon ships "Jade_*" classic duplicates (e.g. Jade_Ahri) that
        // share a name with the current champion - drop them so no dupes show.
        const champList = (Object.values(data.data) as Champion[])
          .filter((c) => !c.id.startsWith('Jade_'));
        champList.sort((a, b) => a.name.localeCompare(b.name));
        setChampions(champList);
        setLoading(false);
      })
      .catch((err) => console.error('Error loading champions:', err));
  }, []);

  useEffect(() => {
    fetch(`${API}/teams`)
      .then((r) => r.json())
      .then((t: string[]) => { setTeamList(t); setModelOnline(true); })
      .catch(() => setModelOnline(false));
    fetch(`${API}/roles`)
      .then((r) => r.json())
      .then((m: Record<string, string>) => setRolesMap(m))
      .catch(() => {});
  }, []);

  const selectTeam = (side: 'blue' | 'red', team: string) => {
    const setTeam = side === 'blue' ? setBlueTeam : setRedTeam;
    const setPlayers = side === 'blue' ? setBluePlayers : setRedPlayers;
    setTeam(team);
    if (!team) {
      setPlayers(['', '', '', '', '']);
      return;
    }
    fetch(`${API}/roster?team=${encodeURIComponent(team)}`)
      .then((r) => r.json())
      .then((players: string[]) => setPlayers(players))
      .catch(() => setPlayers(['', '', '', '', '']));
  };

  // Mirror the two sides. Rosters are swapped from state rather than re-fetched
  // through selectTeam, which would cost two round trips to say what we already
  // know. Picks and bans move with their team on purpose: swapping the labels
  // but leaving the board would attribute one team's draft to the other and
  // quietly make the win probability describe a game nobody is playing.
  const swapSides = () => {
    setBlueWins(redWins);
    setRedWins(blueWins);
    setBlueTeam(redTeam);
    setRedTeam(blueTeam);
    setBluePlayers(redPlayers);
    setRedPlayers(bluePlayers);
    setBluePicks(redPicks);
    setRedPicks(bluePicks);
    setBlueBans(redBans);
    setRedBans(blueBans);
    setTargetSlot(null);
  };

  useEffect(() => {
    if (debounceRef.current) window.clearTimeout(debounceRef.current);
    debounceRef.current = window.setTimeout(() => {
      const blue = bluePicks.filter(Boolean).map((c) => c!.name);
      const red = redPicks.filter(Boolean).map((c) => c!.name);
      if (blue.length === 0 && red.length === 0 && !blueTeam && !redTeam) {
        setProbDraft(null);
        setExpDuration(null); setExpKills(null);
        setSlotStats({ blue: EMPTY_SLOTS, red: EMPTY_SLOTS });
        return;
      }
      fetch(`${API}/predict`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          blue, red, blueTeam: blueTeam || null, redTeam: redTeam || null,
          gameNum, seriesScore: blueWins - redWins,
          // previous winner is only certain when one team has every win so far
          prevWinner: blueWins + redWins === 0 ? null : redWins === 0 ? 'blue' : blueWins === 0 ? 'red' : null,
        }),
      })
        .then((r) => r.json())
        .then((d) => {
          setProbDraft(d.draftOnly != null ? d.draftOnly * 100 : null);
          setExpDuration(d.expDuration != null ? d.expDuration : null);
          setExpKills(d.expKills != null
            ? { total: d.expKills, blue: d.expBlueKills ?? null, red: d.expRedKills ?? null }
            : null);
          setModelOnline(true);
        })
        .catch(() => { setModelOnline(false); setProbDraft(null); setExpDuration(null); setExpKills(null); });

      fetch(`${API}/slotstats`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          blue: bluePicks.map((c) => (c ? c.name : null)),
          red: redPicks.map((c) => (c ? c.name : null)),
          blueTeam: blueTeam || null,
          redTeam: redTeam || null,
        }),
      })
        .then((r) => r.json())
        .then((d) => setSlotStats(d))
        .catch(() => setSlotStats({ blue: EMPTY_SLOTS, red: EMPTY_SLOTS }));
    }, 350);
  }, [bluePicks, redPicks, blueTeam, redTeam, gameNum, blueWins, redWins]);

  // Type anywhere to search. App.tsx keeps every page mounted and only toggles
  // `display`, so this has to stay inert unless the draft tab is the visible
  // one - otherwise typing on the Live/Dota tabs would drive this input.
  useEffect(() => {
    if (!active) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey) return;
      const el = document.activeElement as HTMLElement | null;
      const inField = !!el && (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA'
        || el.tagName === 'SELECT' || el.isContentEditable);

      if (e.key === 'Escape') {
        if (el === searchRef.current) {
          setSearchQuery('');
          searchRef.current?.blur();
        } else if (!inField) {
          setSearchQuery('');
        }
        return;
      }
      // Once the box has focus the browser types into it natively, so this only
      // ever has to catch the FIRST keystroke.
      if (inField) return;

      if (e.key === 'Backspace') {
        e.preventDefault();
        searchRef.current?.focus();
        setSearchQuery((q) => q.slice(0, -1));
        return;
      }
      // Printable single characters only. Space is left alone so it still
      // scrolls the grid; multi-word names work once the box has focus.
      if (e.key.length === 1 && e.key !== ' ') {
        e.preventDefault();
        searchRef.current?.focus();
        setSearchQuery((q) => q + e.key);
      }
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [active]);

  const usedChampIds = useMemo(() => {
    const ids = new Set<string>();
    [...bluePicks, ...redPicks, ...blueBans, ...redBans].forEach((c) => {
      if (c) ids.add(c.id);
    });
    return ids;
  }, [bluePicks, redPicks, blueBans, redBans]);

  
  const nextPick = useMemo(() => {
    for (const [side, idx] of PICK_ORDER) {
      const arr = side === 'blue' ? bluePicks : redPicks;
      if (!arr[idx]) return { side, idx };
    }
    return null;
  }, [bluePicks, redPicks]);

  const fallbackProb = useMemo(() => {
    const b = bluePicks.filter(Boolean).length;
    const r = redPicks.filter(Boolean).length;
    if (b === 0 && r === 0) return 50;
    return Math.max(15, Math.min(85, 50 + (b - r) * 4));
  }, [bluePicks, redPicks]);

  const barDraft = probDraft ?? fallbackProb;

  const ddragonBase = `https://ddragon.leagueoflegends.com/cdn/${gameVersion}`;

  const setters: Record<SlotType, [(Champion | null)[], (v: (Champion | null)[]) => void]> = {
    bluePick: [bluePicks, setBluePicks],
    redPick: [redPicks, setRedPicks],
    blueBan: [blueBans, setBlueBans],
    redBan: [redBans, setRedBans],
  };

  const placeInSlot = (champ: Champion, type: SlotType, index: number) => {
    if (usedChampIds.has(champ.id)) return;
    const [arr, set] = setters[type];
    const n = [...arr];
    n[index] = champ;
    set(n);
    // Clear the query once a champ actually lands, so the next name can be
    // typed straight away instead of backspacing the old one first.
    setSearchQuery('');
  };

  const removeChamp = (type: SlotType, index: number) => {
    const [arr, set] = setters[type];
    if (!arr[index]) return;
    const n = [...arr];
    n[index] = null;
    set(n);
  };

  // Swap two slots' contents. Deliberately bypasses the usedChampIds guard in
  // placeInSlot: both champs are already on the board, so a swap can never
  // introduce a duplicate. A cross-array swap sets each array from its own
  // snapshot, which is why this cannot be two placeInSlot calls.
  const swapSlots = (from: SlotRef, to: SlotRef) => {
    if (from.type === to.type && from.idx === to.idx) return;
    const src = setters[from.type][0][from.idx];
    const dst = setters[to.type][0][to.idx];
    if (from.type === to.type) {
      const [arr, set] = setters[from.type];
      const n = [...arr];
      n[to.idx] = src;
      n[from.idx] = dst;
      set(n);
      return;
    }
    const [fromArr, setFrom] = setters[from.type];
    const [toArr, setTo] = setters[to.type];
    const nf = [...fromArr];
    nf[from.idx] = dst;
    const nt = [...toArr];
    nt[to.idx] = src;
    setFrom(nf);
    setTo(nt);
  };

  const dropOnSlot = (to: SlotRef) => {
    const src = dragSrc;
    setDragSrc(null);
    setDragOver(null);
    if (!src) return;
    if (src.from === 'slot') {
      swapSlots({ type: src.type, idx: src.idx }, to);
      return;
    }
    if (usedChampIds.has(src.champ.id)) return;
    const [arr, set] = setters[to.type];
    const n = [...arr];
    n[to.idx] = src.champ;
    set(n);
    setTargetSlot(null);
    setSelectedChamp(null);
    setSearchQuery('');
  };

  // Spread onto anything a champ can be dropped into.
  const dropProps = (to: SlotRef) => ({
    onDragOver: (e: React.DragEvent) => {
      if (!dragSrc) return;
      e.preventDefault();
      e.dataTransfer.dropEffect = dragSrc.from === 'slot' ? 'move' : 'copy';
      setDragOver((cur) => (cur && cur.type === to.type && cur.idx === to.idx ? cur : to));
    },
    onDrop: (e: React.DragEvent) => { e.preventDefault(); dropOnSlot(to); },
  });

  // Spread onto a slot to make an occupied one draggable.
  const slotDragProps = (type: SlotType, idx: number, champ: Champion | null) => (
    champ ? {
      draggable: true,
      onDragStart: (e: React.DragEvent) => {
        setDragSrc({ from: 'slot', type, idx, champ });
        e.dataTransfer.effectAllowed = 'move';
        // Firefox will not start a drag unless some payload is set.
        e.dataTransfer.setData('text/plain', champ.id);
      },
      onDragEnd: () => { setDragSrc(null); setDragOver(null); },
    } : {}
  );

  const isDragged = (type: SlotType, idx: number) =>
    dragSrc?.from === 'slot' && dragSrc.type === type && dragSrc.idx === idx;


  const handleChampClick = (champ: Champion) => {
    if (usedChampIds.has(champ.id)) return;
    if (selectedChamp?.id === champ.id) {
      setSelectedChamp(null); 
      return;
    }
    
    if (targetSlot) {
      placeInSlot(champ, targetSlot.type, targetSlot.idx);
      setTargetSlot(null);
      setSelectedChamp(null);
      return;
    }
    if (nextPick) {
      placeInSlot(champ, nextPick.side === 'blue' ? 'bluePick' : 'redPick', nextPick.idx);
      setSelectedChamp(null);
    } else {
      setSelectedChamp(champ); 
    }
  };

 
  const handleChampRightClick = (e: React.MouseEvent, champ: Champion) => {
    e.preventDefault();
    if (usedChampIds.has(champ.id)) return;
    setSelectedChamp(selectedChamp?.id === champ.id ? null : champ);
  };

  const handleSlotClick = (type: SlotType, index: number) => {
    if (selectedChamp) {
      placeInSlot(selectedChamp, type, index);
      setSelectedChamp(null);
      setTargetSlot(null);
      return;
    }
    // A filled slot is no longer cleared by left click - drag it to rearrange,
    // right click to remove. Clearing on left click would delete the pick on
    // any drag that happened to end where it started.
    const [arr] = setters[type];
    if (arr[index]) {
      setTargetSlot(null);
      return;
    }
    
    setTargetSlot((cur) =>
      cur && cur.type === type && cur.idx === index ? null : { type, idx: index },
    );
  };

  const handleSlotRightClick = (e: React.MouseEvent, type: SlotType, index: number) => {
    e.preventDefault();
    removeChamp(type, index);
    setTargetSlot((cur) => (cur && cur.type === type && cur.idx === index ? null : cur));
  };


  const sortByRole = () => {
    const sortSide = (picks: (Champion | null)[]) => {
      const out: (Champion | null)[] = [null, null, null, null, null];
      const leftovers: Champion[] = [];
      for (const c of picks) {
        if (!c) continue;
        const role = rolesMap[normChamp(c.name)];
        const idx = ROLE_KEYS.indexOf(role);
        if (idx >= 0 && !out[idx]) out[idx] = c;
        else leftovers.push(c);
      }
      for (const c of leftovers) {
        const i = out.findIndex((x) => !x);
        if (i >= 0) out[i] = c;
      }
      return out;
    };
    setBluePicks(sortSide(bluePicks));
    setRedPicks(sortSide(redPicks));
  };

const filteredChampions = useMemo(() => {
    return champions.filter((champ) => {
      const matchesSearch = champ.name.toLowerCase().includes(searchQuery.toLowerCase());
      if (selectedRole === 'All') return matchesSearch;

      
      const roleKeyMap: Record<string, string> = {
        TOP: 'top', JNG: 'jng', MID: 'mid', ADC: 'bot', SUP: 'sup'
      };
      
      
      if (Object.keys(rolesMap).length > 0) {
        const expectedKey = roleKeyMap[selectedRole];
        const champNorm = normChamp(champ.name);
        return matchesSearch && rolesMap[champNorm] === expectedKey;
      }

      
      const tagMap: Record<string, string> = {
        TOP: 'Fighter', JNG: 'Assassin', MID: 'Mage', ADC: 'Marksman', SUP: 'Support',
      };
      return matchesSearch && champ.tags.includes(tagMap[selectedRole]);
    });
  }, [champions, searchQuery, selectedRole, rolesMap]); 

  if (loading) {
    return (
      <div style={{ flex: 1, backgroundColor: C.bgDeep, color: C.gold, display: 'flex', alignItems: 'center', justifyContent: 'center', fontFamily: 'Georgia, serif', letterSpacing: '3px', fontSize: '14px' }}>
        LOADING ASSETS...
      </div>
    );
  }

  const fmtMinutes = (mins: number) => {
    const totalSec = Math.round(mins * 60);
    return `${Math.floor(totalSec / 60)}:${String(totalSec % 60).padStart(2, '0')}`;
  };

  const fmtGd = (gd: number | null | undefined) => {
    if (gd == null) return null;
    const v = Math.round(gd);
    return `${v >= 0 ? '+' : ''}${v}`;
  };

  const banBox = (type: 'blueBan' | 'redBan', champ: Champion | null, idx: number, side: 'blue' | 'red') => {
    const isTarget = targetSlot?.type === type && targetSlot.idx === idx;
    const isOver = dragOver?.type === type && dragOver.idx === idx;
    return (
    <div
      key={`${type}-${idx}`}
      onClick={() => handleSlotClick(type, idx)}
      onContextMenu={(e) => handleSlotRightClick(e, type, idx)}
      {...slotDragProps(type, idx, champ)}
      {...dropProps({ type, idx })}
      style={{
        width: '56px', height: '56px', backgroundColor: C.bgSlot,
        border: `1px solid ${isOver ? C.goldBright : isTarget ? C.gold : champ ? (side === 'blue' ? C.blueDeep : C.redDeep) : selectedChamp ? `${C.gold}88` : C.border}`,
        borderRadius: '2px', display: 'flex', alignItems: 'center', justifyContent: 'center',
        cursor: champ ? 'grab' : 'pointer', overflow: 'hidden', position: 'relative',
        opacity: isDragged(type, idx) ? 0.35 : 1,
        boxShadow: isOver ? `0 0 12px ${C.gold}aa` : 'none',
        animation: isTarget ? 'nextpulse 1.6s ease-in-out infinite' : 'none',
      }}
      title={champ ? `${champ.name} — drag to move, right-click to remove` : 'Ban slot — click to target it then click a champion, or drag one here'}
    >
      {champ ? (
        <>
          <img src={`${ddragonBase}/img/champion/${champ.image.full}`} style={{ width: '100%', height: '100%', filter: 'grayscale(100%) brightness(0.7)' }} />
          <div style={{ position: 'absolute', inset: 0, background: 'linear-gradient(135deg, transparent 46%, #e84057 46%, #e84057 54%, transparent 54%)', opacity: 0.75 }} />
        </>
      ) : (
        <img src={PLACEHOLDER} style={{ width: '60%', height: '60%', opacity: 0.25 }} />
      )}
    </div>
    );
  };

  const pickSlot = (type: 'bluePick' | 'redPick', champ: Champion | null, idx: number) => {
    const isBlue = type === 'bluePick';
    const label = isBlue ? `B${idx + 1}` : `R${idx + 1}`;
    const player = isBlue ? bluePlayers[idx] : redPlayers[idx];
    const stats: SlotInfo = (isBlue ? slotStats.blue : slotStats.red)[idx] || {};
    const oppChamp = (isBlue ? redPicks : bluePicks)[idx];
    const accent = isBlue ? C.blueBright : C.redBright;
    const deep = isBlue ? C.blueDeep : C.redDeep;
    const isNext = nextPick && nextPick.side === (isBlue ? 'blue' : 'red') && nextPick.idx === idx;
    const isTarget = targetSlot?.type === type && targetSlot.idx === idx;
    const isOver = dragOver?.type === type && dragOver.idx === idx;
    const gradient = isBlue
      ? 'linear-gradient(90deg, rgba(10,150,170,0.10), rgba(1,10,19,0) 60%)'
      : 'linear-gradient(270deg, rgba(200,64,59,0.12), rgba(1,10,19,0) 60%)';

    const portrait = (
      <div style={{ width: '64px', height: '64px', backgroundColor: C.bgDeep, borderRadius: '2px', overflow: 'hidden', display: 'flex', alignItems: 'center', justifyContent: 'center', border: `1px solid ${champ ? deep : C.border}`, flexShrink: 0 }}>
        <img
          src={champ ? `${ddragonBase}/img/champion/${champ.image.full}` : PLACEHOLDER}
          style={{ width: champ ? '100%' : '70%', height: champ ? '100%' : '70%', opacity: champ ? 1 : 0.25 }}
        />
      </div>
    );

    const playerLine = champ && player && stats.playerWr != null && (
      <div style={{ fontSize: '10px', color: C.textMid, marginTop: '5px', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
        <span style={{ color: C.gold }}>{player}</span>
        {' on '}{champ.name}: <span style={{ color: (stats.playerWr ?? 0) >= 0.5 ? C.blueBright : C.redBright, fontWeight: 700 }}>{((stats.playerWr ?? 0) * 100).toFixed(0)}%</span>
        {' '}({stats.playerGames}G)
      </div>
    );

    const matchupLine = champ && oppChamp && stats.muWr != null && (
      <div style={{ fontSize: '10px', color: C.textMid, marginTop: '3px', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', display: 'flex', alignItems: 'center', gap: '3px', justifyContent: isBlue ? 'flex-start' : 'flex-end' }}>
        <span>vs {oppChamp.name}:</span>
        <span style={{ color: (stats.muWr ?? 0) >= 0.5 ? C.blueBright : C.redBright, fontWeight: 700 }}>{((stats.muWr ?? 0) * 100).toFixed(0)}%</span>
        {stats.muGd15 != null && (
          <>
            <span style={{ color: C.gold, fontWeight: 700 }}>{fmtGd(stats.muGd15)}</span>
            <img
              src={GOLD_ICON}
              style={{ width: '10px', height: '10px', objectFit: 'contain' }}
              onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
            />
          </>
        )}
        <span>({stats.muGames}G)</span>
        {stats.muLane && (
          <span
            title={`Master+ solo queue, same lane${slotStats.laneSource?.patch ? `, patch ${slotStats.laneSource.patch}` : ''} (lolalytics). The two champions' pages disagree, so this shows whichever reading is further from 50%.`}
            style={{ fontSize: '8px', letterSpacing: '0.5px', fontWeight: 700, color: C.gold, border: `1px solid ${C.border}`, borderRadius: '2px', padding: '0 3px' }}
          >
            M+
          </span>
        )}
      </div>
    );

    const text = (
      <div style={{ textAlign: isBlue ? 'left' : 'right', flex: 1, minWidth: 0 }}>
        <div style={{ fontWeight: 600, fontSize: '14px', color: champ ? C.goldBright : C.textDim, letterSpacing: '0.5px', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {champ ? champ.name : isTarget ? 'Targeted — pick a champ' : isNext ? 'Picking...' : 'Empty'}
        </div>
        <div style={{ fontSize: '10px', color: accent, marginTop: '4px', letterSpacing: '2px', fontWeight: 700, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {label} · {ROLE_LABELS[idx]}
          {player && <span style={{ color: C.gold, letterSpacing: '1px' }}> · {player.toUpperCase()}</span>}
        </div>
        {playerLine}
        {matchupLine}
      </div>
    );

    return (
      <div
        key={`${type}-${idx}`}
        onClick={() => handleSlotClick(type, idx)}
        onContextMenu={(e) => handleSlotRightClick(e, type, idx)}
        {...slotDragProps(type, idx, champ)}
        {...dropProps({ type, idx })}
        style={{
          flex: 1, minHeight: 0,
          border: isOver ? `1px solid ${C.goldBright}` : isTarget || isNext ? `1px solid ${C.gold}` : `1px solid ${C.border}`,
          borderLeft: isBlue ? `3px solid ${champ ? accent : isTarget || isNext ? C.gold : deep}` : undefined,
          borderRight: !isBlue ? `3px solid ${champ ? accent : isTarget || isNext ? C.gold : deep}` : undefined,
          background: `${gradient}, ${C.bgPanel}`,
          borderRadius: '3px', display: 'flex', alignItems: 'center',
          padding: '8px 14px', gap: '14px',
          cursor: champ ? 'grab' : 'pointer',
          opacity: isDragged(type, idx) ? 0.35 : 1,
          boxShadow: isOver ? `0 0 12px ${C.gold}aa` : 'none',
          transition: 'border-color 0.2s, opacity 0.15s',
          animation: isNext || isTarget ? 'nextpulse 1.6s ease-in-out infinite' : 'none',
        }}
        title={champ
          ? `${champ.name} — drag onto another slot to swap roles, right-click to remove`
          : isTarget
            ? 'Targeted — the next champion you click goes here (click again to cancel)'
            : isNext
              ? 'Next pick — click a champion to place it here, or drag one onto any slot'
              : 'Empty slot — click to target it, then click a champion (or drag one here)'}
      >
        {isBlue ? <>{portrait}{text}</> : <>{text}{portrait}</>}
      </div>
    );
  };

  const canSwap = Boolean(
    blueTeam || redTeam
    || bluePicks.some(Boolean) || redPicks.some(Boolean)
    || blueBans.some(Boolean) || redBans.some(Boolean),
  );

  // Rendered under both TeamSelects; either copy performs the same mirror.
  const swapButton = (
    <div
      onClick={() => { if (canSwap) swapSides(); }}
      title={canSwap
        ? 'Swap sides — teams, players, picks and bans all move across. Saves re-picking the teams between games of a series.'
        : 'Nothing to swap yet — pick a team first'}
      style={{
        fontSize: '10px', letterSpacing: '2px', fontWeight: 700, textAlign: 'center',
        color: canSwap ? C.textMid : C.textDim,
        cursor: canSwap ? 'pointer' : 'default',
        border: `1px solid ${C.border}`, borderRadius: '2px',
        padding: '5px 10px', backgroundColor: C.bgSlot,
        opacity: canSwap ? 1 : 0.45,
        flexShrink: 0,
        transition: 'color 0.15s, opacity 0.15s',
      }}
    >
      ⇄ SWAP SIDES
    </div>
  );

  return (
    <>
      <WinBar prob={barDraft} leftLabel="BLUE SIDE" rightLabel="RED SIDE" centerLabel="DRAFT ONLY" />
      <UnitsStrip
        pBlue={probDraft != null ? probDraft / 100 : null}
        blueTeam={blueTeam}
        redTeam={redTeam}
        complete={bluePicks.every(Boolean) && redPicks.every(Boolean)}
        picks={bluePicks.filter(Boolean).length + redPicks.filter(Boolean).length}
        gameLabel={`game ${gameNum}${blueWins + redWins ? `, series ${blueWins}-${redWins}` : ''}`}
      >
        <span title="Game number in the series and the score before this game. The draft model uses both.">
          GAME{' '}
          <select value={gameNum} onChange={(e) => setGameNum(Number(e.target.value))}
            style={{ backgroundColor: C.bgSlot, color: C.goldBright, border: `1px solid ${C.border}`, fontSize: '11px' }}>
            {[1, 2, 3, 4, 5].map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
          {'  '}SERIES{' '}
          <select value={blueWins} onChange={(e) => setBlueWins(Number(e.target.value))}
            style={{ backgroundColor: C.bgSlot, color: C.blueBright, border: `1px solid ${C.border}`, fontSize: '11px' }}>
            {[0, 1, 2].map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
          {' - '}
          <select value={redWins} onChange={(e) => setRedWins(Number(e.target.value))}
            style={{ backgroundColor: C.bgSlot, color: C.redBright, border: `1px solid ${C.border}`, fontSize: '11px' }}>
            {[0, 1, 2].map((n) => <option key={n} value={n}>{n}</option>)}
          </select>
        </span>
      </UnitsStrip>

      {modelStats && (
        <div title="How often the side the model favoured actually won, on games the model was never trained on (model/train_model.py writes this on every retrain)"
          style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '22px', flexWrap: 'wrap', padding: '6px 48px', backgroundColor: C.bgPanel, borderBottom: `1px solid ${C.border}`, fontSize: '11px', letterSpacing: '1.2px', color: C.textMid }}>
          <span>MODEL BACKTEST · {modelStats.year} · {modelStats.games.toLocaleString()} GAMES</span>
          <span>
            DRAFT ONLY{' '}
            <span style={{ color: C.goldBright, fontWeight: 700, fontSize: '13px' }}>{(100 * modelStats.draft_only.acc).toFixed(1)}%</span>
            <span style={{ color: C.textDim }}> right · AUC {modelStats.draft_only.auc.toFixed(3)}</span>
          </span>
          <span>
            DRAFT + TEAM{' '}
            <span style={{ color: C.goldBright, fontWeight: 700, fontSize: '13px' }}>{(100 * modelStats.draft_team.acc).toFixed(1)}%</span>
            <span style={{ color: C.textDim }}> right · AUC {modelStats.draft_team.auc.toFixed(3)}</span>
          </span>
        </div>
      )}

      {(expDuration != null || expKills != null) && (
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '7px 48px', backgroundColor: C.bgPanel, borderBottom: `1px solid ${C.border}`, fontSize: '11px', letterSpacing: '1.5px' }}>
          <span style={{ color: C.textMid, width: '330px' }}>
            {expKills?.blue != null && (
              <>
                PROJ. KILLS{' '}
                <span style={{ color: C.blueBright, fontWeight: 700, fontSize: '13px', letterSpacing: '0.5px' }}>{expKills.blue.toFixed(1)}</span>
              </>
            )}
          </span>
          <span style={{ color: C.textMid, textAlign: 'center' }}>
            {expDuration != null && (
              <>
                PROJ. GAME TIME{' '}
                <span style={{ color: C.goldBright, fontWeight: 700, fontSize: '13px', letterSpacing: '0.5px' }}>{fmtMinutes(expDuration)}</span>
              </>
            )}
            {expDuration != null && expKills != null && <span style={{ color: C.textDim }}>{'  ·  '}</span>}
            {expKills != null && (
              <>
                TOTAL KILLS{' '}
                <span style={{ color: C.goldBright, fontWeight: 700, fontSize: '13px', letterSpacing: '0.5px' }}>{expKills.total.toFixed(1)}</span>
              </>
            )}
          </span>
          <span style={{ color: C.textMid, width: '330px', textAlign: 'right' }}>
            {expKills?.red != null && (
              <>
                <span style={{ color: C.redBright, fontWeight: 700, fontSize: '13px', letterSpacing: '0.5px' }}>{expKills.red.toFixed(1)}</span>
                {' '}PROJ. KILLS
              </>
            )}
          </span>
        </div>
      )}

      <div style={{ backgroundColor: C.bgPanel, padding: '12px 48px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderBottom: `1px solid ${C.border}` }}>
        <div style={{ display: 'flex', gap: '10px' }}>
          {blueBans.map((champ, idx) => banBox('blueBan', champ, idx, 'blue'))}
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '6px' }}>
          <div style={{ fontSize: '12px', letterSpacing: '4px', color: C.gold, fontWeight: 600, fontFamily: 'Georgia, serif' }}>BANS</div>
          <div
            onClick={sortByRole}
            style={{ fontSize: '10px', letterSpacing: '2px', color: C.textMid, fontWeight: 700, cursor: 'pointer', border: `1px solid ${C.border}`, borderRadius: '2px', padding: '4px 12px', backgroundColor: C.bgSlot }}
            title="Rearrange picks into their usual roles (top/jng/mid/bot/sup). Not locked — remove and re-place manually for off-role picks."
          >
            ⇅ SORT ROLES
          </div>
        </div>
        <div style={{ display: 'flex', gap: '10px' }}>
          {redBans.map((champ, idx) => banBox('redBan', champ, idx, 'red'))}
        </div>
      </div>

      <div style={{ display: 'flex', flex: 1, padding: '16px 32px 28px', gap: '28px', overflow: 'hidden', minHeight: 0 }}>

        
        <div style={{ width: '330px', display: 'flex', flexDirection: 'column', gap: '12px', minHeight: 0 }}>
          <h2 style={{ fontSize: '13px', color: C.blueBright, margin: 0, textAlign: 'center', letterSpacing: '4px', fontFamily: 'Georgia, serif', fontWeight: 600 }}>BLUE SIDE</h2>
          <TeamSelect side="blue" value={blueTeam} teams={teamList} onSelect={(t) => selectTeam('blue', t)} online={modelOnline} />
          {swapButton}
          {bluePicks.map((champ, idx) => pickSlot('bluePick', champ, idx))}
        </div>

        <div style={{ flex: 1, maxWidth: '880px', margin: '0 auto', display: 'flex', flexDirection: 'column', backgroundColor: C.bgPanel, borderRadius: '4px', border: `1px solid ${C.border}`, overflow: 'hidden', minHeight: 0 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '12px 20px', borderBottom: `1px solid ${C.border}`, gap: '14px' }}>
            <input
              ref={searchRef}
              type="text"
              placeholder="Type to search champions..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              style={{ backgroundColor: C.bgSlot, border: `1px solid ${C.border}`, borderRadius: '2px', color: C.goldBright, fontSize: '14px', outline: 'none', padding: '8px 14px', width: '200px' }}
            />
            <div style={{ fontSize: '9px', letterSpacing: '1px', color: C.textDim, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', flex: 1, textAlign: 'center' }}>
              {selectedChamp
                ? `${selectedChamp.name.toUpperCase()} SELECTED — CLICK ANY SLOT (OR CLICK IT AGAIN TO CANCEL)`
                : dragSrc
                  ? 'DROP ON A SLOT TO PLACE IT — DROP ON A FILLED SLOT TO SWAP'
                  : !nextPick
                    ? 'DRAFT COMPLETE'
                    : ''}
            </div>
            <div style={{ display: 'flex', gap: '16px' }}>
              {['All', 'TOP', 'JNG', 'MID', 'ADC', 'SUP'].map((role) => (
                <span
                  key={role}
                  onClick={() => setSelectedRole(role)}
                  style={{ fontSize: '12px', fontWeight: 700, cursor: 'pointer', letterSpacing: '1.5px', color: selectedRole === role ? C.gold : C.textDim, borderBottom: selectedRole === role ? `2px solid ${C.gold}` : '2px solid transparent', paddingBottom: '3px', transition: 'color 0.15s' }}
                >
                  {role}
                </span>
              ))}
            </div>
          </div>

          <div className="no-scrollbar" style={{ flex: 1, overflowY: 'auto', padding: '22px', display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(70px, 1fr))', gap: '20px 14px', alignContent: 'start' }}>
            {filteredChampions.map((champ) => {
              const isSelected = selectedChamp?.id === champ.id;
              const isUsed = usedChampIds.has(champ.id);
              return (
                <div
                  key={champ.id}
                  className="champ-card"
                  onClick={() => handleChampClick(champ)}
                  onContextMenu={(e) => handleChampRightClick(e, champ)}
                  draggable={!isUsed}
                  onDragStart={(e) => {
                    if (isUsed) { e.preventDefault(); return; }
                    setDragSrc({ from: 'pool', champ });
                    e.dataTransfer.effectAllowed = 'copy';
                    e.dataTransfer.setData('text/plain', champ.id);
                  }}
                  onDragEnd={() => { setDragSrc(null); setDragOver(null); }}
                  style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', cursor: isUsed ? 'not-allowed' : 'grab', gap: '7px', opacity: isUsed ? 0.35 : dragSrc?.from === 'pool' && dragSrc.champ.id === champ.id ? 0.4 : 1, transition: 'opacity 0.2s' }}
                  title={isUsed ? champ.name : `${champ.name} — click to pick, drag onto any slot, right-click to select for manual placement/ban`}
                >
                  <div style={{ width: '100%', aspectRatio: '1 / 1', borderRadius: '2px', overflow: 'hidden', border: isSelected ? `2px solid ${C.gold}` : `2px solid ${isUsed ? 'transparent' : C.border}`, boxShadow: isSelected ? `0 0 10px ${C.gold}66` : 'none' }}>
                    <img
                      className="champ-img"
                      src={`${ddragonBase}/img/champion/${champ.image.full}`}
                      style={{ width: '100%', height: '100%', objectFit: 'cover', filter: isUsed ? 'grayscale(100%)' : 'none', transition: 'transform 0.2s' }}
                    />
                  </div>
                  <div style={{ fontSize: '11px', color: isSelected ? C.gold : isUsed ? C.textDim : C.textMid, textAlign: 'center', letterSpacing: '0.3px', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', width: '100%' }}>
                    {champ.name}
                  </div>
                </div>
              );
            })}
          </div>
        </div>

        
        <div style={{ width: '330px', display: 'flex', flexDirection: 'column', gap: '12px', minHeight: 0 }}>
          <h2 style={{ fontSize: '13px', color: C.redBright, margin: 0, textAlign: 'center', letterSpacing: '4px', fontFamily: 'Georgia, serif', fontWeight: 600 }}>RED SIDE</h2>
          <TeamSelect side="red" value={redTeam} teams={teamList} onSelect={(t) => selectTeam('red', t)} online={modelOnline} />
          {swapButton}
          {redPicks.map((champ, idx) => pickSlot('redPick', champ, idx))}
        </div>

      </div>
    </>
  );
}
