import { useState, useEffect, useMemo, useRef } from 'react';

interface Champion {
  id: string;
  name: string;
  image: { full: string };
  tags: string[];
}

type SlotType = 'bluePick' | 'redPick' | 'blueBan' | 'redBan';

const PLACEHOLDER = '/assets/roles/ChampionSquare.png';
const API = 'http://localhost:8000';
const ROLE_LABELS = ['TOP', 'JNG', 'MID', 'BOT', 'SUP'];

const C = {
  bgDeep: '#010a13',
  bgPanel: '#0a0e13',
  bgSlot: '#0d1117',
  border: '#1e2328',
  gold: '#c8aa6e',
  goldBright: '#f0e6d2',
  textDim: '#5b5a56',
  textMid: '#a09b8c',
  blue: '#0a96aa',
  blueBright: '#0ac8b9',
  blueDeep: '#0a3242',
  red: '#c6403b',
  redBright: '#e84057',
  redDeep: '#3c1214',
};

/* ---------- League-styled team dropdown ---------- */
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
      {/* Trigger */}
      <div
        onClick={() => online && setOpen(!open)}
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          padding: '9px 14px',
          backgroundColor: C.bgSlot,
          border: `1px solid ${value ? deep : C.border}`,
          borderBottom: open ? `1px solid ${C.gold}` : `1px solid ${value ? deep : C.border}`,
          borderRadius: '2px',
          cursor: online ? 'pointer' : 'default',
          boxShadow: value ? `inset 0 0 12px ${isBlue ? 'rgba(10,150,170,0.12)' : 'rgba(200,64,59,0.12)'}` : 'none',
          transition: 'border-color 0.2s',
        }}
      >
        <span style={{
          fontSize: '12px',
          fontWeight: value ? 700 : 400,
          letterSpacing: value ? '1.5px' : '0.5px',
          color: value ? C.goldBright : C.textDim,
          fontFamily: value ? 'Georgia, serif' : 'inherit',
          whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
        }}>
          {value || (online ? 'SELECT TEAM' : 'MODEL OFFLINE')}
        </span>
        <span style={{
          color: value ? accent : C.gold,
          fontSize: '9px',
          transform: open ? 'rotate(180deg)' : 'none',
          transition: 'transform 0.2s',
          marginLeft: '8px',
          flexShrink: 0,
        }}>
          ▼
        </span>
      </div>

      {/* Panel */}
      {open && (
        <div style={{
          position: 'absolute',
          top: 'calc(100% + 4px)',
          left: 0,
          right: 0,
          zIndex: 50,
          backgroundColor: C.bgPanel,
          border: `1px solid ${C.gold}55`,
          borderRadius: '2px',
          boxShadow: '0 8px 24px rgba(0,0,0,0.7)',
          overflow: 'hidden',
        }}>
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search teams..."
            style={{
              width: '100%',
              boxSizing: 'border-box',
              padding: '8px 12px',
              backgroundColor: C.bgSlot,
              border: 'none',
              borderBottom: `1px solid ${C.border}`,
              color: C.goldBright,
              fontSize: '12px',
              outline: 'none',
            }}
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
              <div style={{ padding: '12px 14px', fontSize: '11px', color: C.textDim, letterSpacing: '1px' }}>
                NO TEAMS FOUND
              </div>
            )}
            {filtered.map((t) => (
              <div
                key={t}
                className="team-option"
                onClick={() => { onSelect(t); setOpen(false); setQuery(''); }}
                style={{
                  padding: '9px 14px',
                  fontSize: '12px',
                  letterSpacing: '0.5px',
                  color: t === value ? C.gold : C.textMid,
                  backgroundColor: t === value ? `${deep}66` : 'transparent',
                  cursor: 'pointer',
                  display: 'flex',
                  alignItems: 'center',
                  gap: '10px',
                }}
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

export default function App() {
  const [gameVersion, setGameVersion] = useState<string>('');
  const [champions, setChampions] = useState<Champion[]>([]);
  const [loading, setLoading] = useState<boolean>(true);
  const [searchQuery, setSearchQuery] = useState<string>('');
  const [selectedRole, setSelectedRole] = useState<string>('All');
  const [selectedChamp, setSelectedChamp] = useState<Champion | null>(null);

  const [bluePicks, setBluePicks] = useState<(Champion | null)[]>([null, null, null, null, null]);
  const [redPicks, setRedPicks] = useState<(Champion | null)[]>([null, null, null, null, null]);
  const [blueBans, setBlueBans] = useState<(Champion | null)[]>([null, null, null, null, null]);
  const [redBans, setRedBans] = useState<(Champion | null)[]>([null, null, null, null, null]);

  // Teams (2026 only, from the model API) + rosters + both model probabilities
  const [teamList, setTeamList] = useState<string[]>([]);
  const [blueTeam, setBlueTeam] = useState<string>('');
  const [redTeam, setRedTeam] = useState<string>('');
  const [bluePlayers, setBluePlayers] = useState<string[]>(['', '', '', '', '']);
  const [redPlayers, setRedPlayers] = useState<string[]>(['', '', '', '', '']);
  const [probLR, setProbLR] = useState<number | null>(null);
  const [probLGBM, setProbLGBM] = useState<number | null>(null);
  const [modelOnline, setModelOnline] = useState<boolean>(false);
  const debounceRef = useRef<number | null>(null);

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
        const champList = Object.values(data.data) as Champion[];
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
  }, []);

  // Team selected -> pull its 2026 roster (top, jng, mid, bot, sup)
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

  useEffect(() => {
    if (debounceRef.current) window.clearTimeout(debounceRef.current);
    debounceRef.current = window.setTimeout(() => {
      const blue = bluePicks.filter(Boolean).map((c) => c!.name);
      const red = redPicks.filter(Boolean).map((c) => c!.name);
      if (blue.length === 0 && red.length === 0 && !blueTeam && !redTeam) {
        setProbLR(null);
        setProbLGBM(null);
        return;
      }
      fetch(`${API}/predict`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ blue, red, blueTeam: blueTeam || null, redTeam: redTeam || null }),
      })
        .then((r) => r.json())
        .then((d) => {
          setProbLR(d.blueWinProbLR != null ? d.blueWinProbLR * 100 : null);
          setProbLGBM(d.blueWinProbLGBM != null ? d.blueWinProbLGBM * 100 : null);
          setModelOnline(true);
        })
        .catch(() => { setModelOnline(false); setProbLR(null); setProbLGBM(null); });
    }, 350);
  }, [bluePicks, redPicks, blueTeam, redTeam]);

  const usedChampIds = useMemo(() => {
    const ids = new Set<string>();
    [...bluePicks, ...redPicks, ...blueBans, ...redBans].forEach((c) => {
      if (c) ids.add(c.id);
    });
    return ids;
  }, [bluePicks, redPicks, blueBans, redBans]);

  const fallbackProb = useMemo(() => {
    const activeBluePicks = bluePicks.filter(Boolean).length;
    const activeRedPicks = redPicks.filter(Boolean).length;
    if (activeBluePicks === 0 && activeRedPicks === 0) return 50;
    const baseOffset = (activeBluePicks - activeRedPicks) * 4;
    return Math.max(15, Math.min(85, 50 + baseOffset));
  }, [bluePicks, redPicks]);

  // Main bar uses LightGBM when available, else LogReg, else heuristic
  const winProbability = probLGBM ?? probLR ?? fallbackProb;

  const ddragonBase = `https://ddragon.leagueoflegends.com/cdn/${gameVersion}`;

  const setters: Record<SlotType, [(Champion | null)[], (v: (Champion | null)[]) => void]> = {
    bluePick: [bluePicks, setBluePicks],
    redPick: [redPicks, setRedPicks],
    blueBan: [blueBans, setBlueBans],
    redBan: [redBans, setRedBans],
  };

  const placeChamp = (type: SlotType, index: number) => {
    if (!selectedChamp || usedChampIds.has(selectedChamp.id)) return;
    const [arr, set] = setters[type];
    const n = [...arr];
    n[index] = selectedChamp;
    set(n);
    setSelectedChamp(null);
  };

  const removeChamp = (type: SlotType, index: number) => {
    const [arr, set] = setters[type];
    if (!arr[index]) return;
    const n = [...arr];
    n[index] = null;
    set(n);
  };

  const handleSlotClick = (type: SlotType, index: number) => {
    if (selectedChamp) placeChamp(type, index);
    else removeChamp(type, index);
  };

  const handleSlotRightClick = (e: React.MouseEvent, type: SlotType, index: number) => {
    e.preventDefault();
    removeChamp(type, index);
  };

  const filteredChampions = useMemo(() => {
    return champions.filter((champ) => {
      const matchesSearch = champ.name.toLowerCase().includes(searchQuery.toLowerCase());
      if (selectedRole === 'All') return matchesSearch;
      const tagMap: Record<string, string> = {
        TOP: 'Fighter', JNG: 'Assassin', MID: 'Mage', ADC: 'Marksman', SUP: 'Support',
      };
      return matchesSearch && champ.tags.includes(tagMap[selectedRole]);
    });
  }, [champions, searchQuery, selectedRole]);

  if (loading) {
    return (
      <div style={{ height: '100vh', backgroundColor: C.bgDeep, color: C.gold, display: 'flex', alignItems: 'center', justifyContent: 'center', fontFamily: 'Georgia, serif', letterSpacing: '3px', fontSize: '14px' }}>
        LOADING ASSETS...
      </div>
    );
  }

  const banBox = (type: 'blueBan' | 'redBan', champ: Champion | null, idx: number, side: 'blue' | 'red') => (
    <div
      key={`${type}-${idx}`}
      onClick={() => handleSlotClick(type, idx)}
      onContextMenu={(e) => handleSlotRightClick(e, type, idx)}
      style={{
        width: '56px',
        height: '56px',
        backgroundColor: C.bgSlot,
        border: `1px solid ${champ ? (side === 'blue' ? C.blueDeep : C.redDeep) : C.border}`,
        borderRadius: '2px',
        display: 'flex',
        alignItems: 'center',
        justifyContent: 'center',
        cursor: 'pointer',
        overflow: 'hidden',
        position: 'relative',
      }}
      title={champ ? `${champ.name} (click or right-click to remove)` : 'Ban slot'}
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

  const pickSlot = (type: 'bluePick' | 'redPick', champ: Champion | null, idx: number) => {
    const isBlue = type === 'bluePick';
    const label = isBlue ? `B${idx + 1}` : `R${idx + 1}`;
    const player = isBlue ? bluePlayers[idx] : redPlayers[idx];
    const accent = isBlue ? C.blueBright : C.redBright;
    const deep = isBlue ? C.blueDeep : C.redDeep;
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

    const text = (
      <div style={{ textAlign: isBlue ? 'left' : 'right', flex: 1, minWidth: 0 }}>
        <div style={{ fontWeight: 600, fontSize: '15px', color: champ ? C.goldBright : C.textDim, letterSpacing: '0.5px', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {champ ? champ.name : 'Empty'}
        </div>
        <div style={{ fontSize: '11px', color: accent, marginTop: '6px', letterSpacing: '2px', fontWeight: 700, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
          {label} · {ROLE_LABELS[idx]}
          {player && <span style={{ color: C.gold, letterSpacing: '1px' }}> · {player.toUpperCase()}</span>}
        </div>
      </div>
    );

    return (
      <div
        key={`${type}-${idx}`}
        onClick={() => handleSlotClick(type, idx)}
        onContextMenu={(e) => handleSlotRightClick(e, type, idx)}
        style={{
          flex: 1,
          minHeight: 0,
          border: `1px solid ${C.border}`,
          borderLeft: isBlue ? `3px solid ${champ ? accent : deep}` : `1px solid ${C.border}`,
          borderRight: !isBlue ? `3px solid ${champ ? accent : deep}` : `1px solid ${C.border}`,
          background: `${gradient}, ${C.bgPanel}`,
          borderRadius: '3px',
          display: 'flex',
          alignItems: 'center',
          padding: '10px 14px',
          gap: '16px',
          cursor: 'pointer',
          transition: 'border-color 0.2s',
        }}
        title={champ ? `${champ.name} (click or right-click to remove)` : 'Empty slot'}
      >
        {isBlue ? <>{portrait}{text}</> : <>{text}{portrait}</>}
      </div>
    );
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100vh', width: '100vw', backgroundColor: C.bgDeep, color: C.goldBright, fontFamily: "'Segoe UI', 'Helvetica Neue', sans-serif", userSelect: 'none', overflow: 'hidden' }}>

      <style>{`
        .no-scrollbar { scrollbar-width: none; -ms-overflow-style: none; }
        .no-scrollbar::-webkit-scrollbar { display: none; width: 0; height: 0; }
        .champ-card:hover .champ-img { transform: scale(1.08); }
        .team-option:hover { background-color: #1e232866 !important; color: #f0e6d2 !important; }
      `}</style>

      {/* 1. Win Probability Bar */}
      <div style={{ width: '100%', height: '42px', display: 'flex', position: 'relative', fontSize: '13px', fontWeight: 700, letterSpacing: '1.5px', borderBottom: `1px solid ${C.border}` }}>
        <div style={{ width: `${winProbability}%`, background: `linear-gradient(90deg, #0a3242, ${C.blue})`, display: 'flex', alignItems: 'center', paddingLeft: '20px', transition: 'width 0.5s ease-out', color: '#cdfafa' }}>
          BLUE SIDE&nbsp;<span style={{ color: '#fff' }}>{winProbability.toFixed(1)}%</span>
        </div>
        <div style={{ width: `${100 - winProbability}%`, background: `linear-gradient(270deg, #3c1214, ${C.red})`, display: 'flex', alignItems: 'center', justifyContent: 'flex-end', paddingRight: '20px', transition: 'width 0.5s ease-out', color: '#ffd9dc' }}>
          <span style={{ color: '#fff' }}>{(100 - winProbability).toFixed(1)}%</span>&nbsp;RED SIDE
          {!modelOnline && (
            <span style={{ marginLeft: '14px', fontSize: '10px', color: '#ffd9dc99', letterSpacing: '1px' }}>HEURISTIC</span>
          )}
        </div>
        <div style={{ position: 'absolute', left: `${winProbability}%`, top: 0, bottom: 0, width: '2px', backgroundColor: C.gold, transition: 'left 0.5s ease-out' }} />
      </div>

      {/* 1b. Model comparison strip (LogReg vs LightGBM, blue side) */}
      {(probLR !== null || probLGBM !== null) && (
        <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', gap: '28px', padding: '5px 0', backgroundColor: C.bgPanel, borderBottom: `1px solid ${C.border}`, fontSize: '10px', letterSpacing: '2px', fontWeight: 600 }}>
          <span style={{ color: C.textDim }}>BLUE WIN —</span>
          {probLR !== null && (
            <span style={{ color: C.textMid }}>
              LOGREG&nbsp;<span style={{ color: probLR >= 50 ? C.blueBright : C.redBright, fontWeight: 700 }}>{probLR.toFixed(1)}%</span>
            </span>
          )}
          {probLGBM !== null && (
            <span style={{ color: C.textMid }}>
              LIGHTGBM&nbsp;<span style={{ color: probLGBM >= 50 ? C.blueBright : C.redBright, fontWeight: 700 }}>{probLGBM.toFixed(1)}%</span>
            </span>
          )}
          {probLR !== null && probLGBM !== null && (
            <span style={{ color: C.textDim }}>Δ {Math.abs(probLGBM - probLR).toFixed(1)}%</span>
          )}
        </div>
      )}

      {/* 2. Bans Area */}
      <div style={{ backgroundColor: C.bgPanel, padding: '14px 48px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', borderBottom: `1px solid ${C.border}` }}>
        <div style={{ display: 'flex', gap: '10px' }}>
          {blueBans.map((champ, idx) => banBox('blueBan', champ, idx, 'blue'))}
        </div>
        <div style={{ fontSize: '12px', letterSpacing: '4px', color: C.gold, fontWeight: 600, fontFamily: 'Georgia, serif' }}>BANS</div>
        <div style={{ display: 'flex', gap: '10px' }}>
          {redBans.map((champ, idx) => banBox('redBan', champ, idx, 'red'))}
        </div>
      </div>

      {/* 3. Main Draft Area */}
      <div style={{ display: 'flex', flex: 1, padding: '20px 32px', gap: '28px', overflow: 'hidden', minHeight: 0 }}>

        {/* Blue Picks */}
        <div style={{ width: '320px', display: 'flex', flexDirection: 'column', gap: '18px', minHeight: 0 }}>
          <h2 style={{ fontSize: '13px', color: C.blueBright, margin: 0, textAlign: 'center', letterSpacing: '4px', fontFamily: 'Georgia, serif', fontWeight: 600 }}>BLUE SIDE</h2>
          <TeamSelect side="blue" value={blueTeam} teams={teamList} onSelect={(t) => selectTeam('blue', t)} online={modelOnline} />
          {bluePicks.map((champ, idx) => pickSlot('bluePick', champ, idx))}
        </div>

        {/* Champion Select Grid */}
        <div style={{ flex: 1, maxWidth: '880px', margin: '0 auto', display: 'flex', flexDirection: 'column', backgroundColor: C.bgPanel, borderRadius: '4px', border: `1px solid ${C.border}`, overflow: 'hidden', minHeight: 0 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '14px 20px', borderBottom: `1px solid ${C.border}` }}>
            <input
              type="text"
              placeholder="Search champions..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              style={{ backgroundColor: C.bgSlot, border: `1px solid ${C.border}`, borderRadius: '2px', color: C.goldBright, fontSize: '14px', outline: 'none', padding: '8px 14px', width: '220px' }}
            />
            <div style={{ display: 'flex', gap: '18px' }}>
              {['All', 'TOP', 'JNG', 'MID', 'ADC', 'SUP'].map((role) => (
                <span
                  key={role}
                  onClick={() => setSelectedRole(role)}
                  style={{
                    fontSize: '12px',
                    fontWeight: 700,
                    cursor: 'pointer',
                    letterSpacing: '1.5px',
                    color: selectedRole === role ? C.gold : C.textDim,
                    borderBottom: selectedRole === role ? `2px solid ${C.gold}` : '2px solid transparent',
                    paddingBottom: '3px',
                    transition: 'color 0.15s',
                  }}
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
                  onClick={() => { if (!isUsed) setSelectedChamp(isSelected ? null : champ); }}
                  style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', cursor: isUsed ? 'not-allowed' : 'pointer', gap: '7px', opacity: isUsed ? 0.35 : 1, transition: 'opacity 0.2s' }}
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

        {/* Red Picks */}
        <div style={{ width: '320px', display: 'flex', flexDirection: 'column', gap: '18px', minHeight: 0 }}>
          <h2 style={{ fontSize: '13px', color: C.redBright, margin: 0, textAlign: 'center', letterSpacing: '4px', fontFamily: 'Georgia, serif', fontWeight: 600 }}>RED SIDE</h2>
          <TeamSelect side="red" value={redTeam} teams={teamList} onSelect={(t) => selectTeam('red', t)} online={modelOnline} />
          {redPicks.map((champ, idx) => pickSlot('redPick', champ, idx))}
        </div>

      </div>
    </div>
  );
}
