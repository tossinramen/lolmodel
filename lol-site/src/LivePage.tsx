import { useState, useEffect, useMemo } from 'react';
import { API, C, ROLE_LABELS } from './shared';
import type { Champion } from './shared';

const LOLESPORTS = 'https://esports-api.lolesports.com/persisted/gw';
const FEED = 'https://feed.lolesports.com/livestats/v1';
const LOL_KEY = '0TvQnueqKa5mxJntVWt0w4LpLfEkrV1Ta8rQBb9Z';
const HEADERS = { 'x-api-key': LOL_KEY };

interface EventTeam { name: string; code: string; image: string; id?: string; }
interface LolEvent {
  startTime: string;
  state: 'unstarted' | 'inProgress' | 'completed';
  league: { name: string; slug: string };
  match?: { id: string; teams: EventTeam[]; strategy?: { count: number } };
}
interface LiveDraft {
  blueTeam: string;
  redTeam: string;
  blue: { championId: string; player: string; role: string }[];
  red: { championId: string; player: string; role: string }[];
}

const ROLE_SORT: Record<string, number> = { top: 0, jungle: 1, mid: 2, bottom: 3, support: 4 };

const LEAGUE_FILTERS = ['ALL', 'Internationals', 'LCK', 'LPL', 'LEC', 'LCS', 'Other'];
function leagueBucket(name: string): string {
  const n = name.toLowerCase();
  if (['msi', 'mid-season', 'world', 'ewc', 'esports world cup', 'first stand'].some((k) => n.includes(k))) return 'Internationals';
  if (n.includes('lck')) return 'LCK';
  if (n.includes('lpl')) return 'LPL';
  if (n.includes('lec')) return 'LEC';
  if (n.includes('lcs') || n.includes('lta')) return 'LCS';
  return 'Other';
}

function fmtTime(iso: string): { day: string; time: string } {
  const d = new Date(iso);
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const that = new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const diffDays = Math.round((that.getTime() - today.getTime()) / 86400000);
  const day =
    diffDays === 0 ? 'Today' :
    diffDays === 1 ? 'Tomorrow' :
    d.toLocaleDateString(undefined, { day: 'numeric', month: 'short' });
  const time = d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', hour12: false });
  return { day, time };
}

function dayKey(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' });
}

export default function LivePage({ active }: { active: boolean }) {
  const [events, setEvents] = useState<LolEvent[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [leagueFilter, setLeagueFilter] = useState('ALL');
  const [dayFilter, setDayFilter] = useState('ALL');
  const [selected, setSelected] = useState<LolEvent | null>(null);
  const [draft, setDraft] = useState<LiveDraft | null>(null);
  const [draftLoading, setDraftLoading] = useState(false);
  const [prob, setProb] = useState<{ draftOnly: number; withTeam: number } | null>(null);
  const [gameVersion, setGameVersion] = useState('');
  const [champNames, setChampNames] = useState<Record<string, string>>({});
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    fetch('https://ddragon.leagueoflegends.com/api/versions.json')
      .then((r) => r.json())
      .then((v) => {
        setGameVersion(v[0]);
        return fetch(`https://ddragon.leagueoflegends.com/cdn/${v[0]}/data/en_US/champion.json`);
      })
      .then((r) => r.json())
      .then((data) => {
        const names: Record<string, string> = {};
        (Object.values(data.data) as Champion[]).forEach((c) => { names[c.id] = c.name; });
        setChampNames(names);
      })
      .catch(() => {});
  }, []);

  const loadSchedule = () => {
    setLoading(true);
    setError('');
    Promise.all([
      fetch(`${LOLESPORTS}/getLive?hl=en-US`, { headers: HEADERS }).then((r) => r.json()).catch(() => null),
      fetch(`${LOLESPORTS}/getSchedule?hl=en-US`, { headers: HEADERS }).then((r) => r.json()).catch(() => null),
    ])
      .then(([live, sched]) => {
        const liveEvents: LolEvent[] = live?.data?.schedule?.events?.filter((e: any) => e.match) ?? [];
        const schedEvents: LolEvent[] = sched?.data?.schedule?.events?.filter((e: any) => e.match) ?? [];
        const seen = new Set(liveEvents.map((e) => e.match!.id));
        const upcoming = schedEvents.filter(
          (e) => e.state === 'unstarted' && !seen.has(e.match!.id),
        );
        const all = [...liveEvents, ...upcoming].sort(
          (a, b) => new Date(a.startTime).getTime() - new Date(b.startTime).getTime(),
        );
        setEvents(all);
        if (all.length === 0 && !live && !sched) setError('Could not reach the lolesports API.');
      })
      .catch(() => setError('Could not reach the lolesports API.'))
      .finally(() => { setLoading(false); setLoaded(true); });
  };


  useEffect(() => {
    if (active && !loaded) loadSchedule();
  }, [active, loaded]);

  const openLiveMatch = (ev: LolEvent) => {
    setSelected(ev);
    setDraft(null);
    setProb(null);
    setDraftLoading(true);

    fetch(`${LOLESPORTS}/getEventDetails?hl=en-US&id=${ev.match!.id}`, { headers: HEADERS })
      .then((r) => r.json())
      .then(async (d) => {
        const games = d?.data?.event?.match?.games ?? [];
        const game = games.find((g: any) => g.state === 'inProgress') ?? games[games.length - 1];
        if (!game) throw new Error('no game');
        const win = await fetch(`${FEED}/window/${game.id}`).then((r) => r.json());
        const meta = win.gameMetadata;
        const evTeams: EventTeam[] = d?.data?.event?.match?.teams ?? ev.match!.teams;
        const teamById = (id: string) =>
          evTeams.find((t: any) => String(t.id) === String(id))?.name;

        const mkSide = (m: any) =>
          (m.participantMetadata as any[])
            .map((p) => ({
              championId: p.championId,
              player: (p.summonerName || '').split(' ').slice(1).join(' ') || p.summonerName,
              role: p.role,
            }))
            .sort((a, b) => (ROLE_SORT[a.role] ?? 9) - (ROLE_SORT[b.role] ?? 9));

        const ld: LiveDraft = {
          blueTeam: teamById(meta.blueTeamMetadata.esportsTeamId) || evTeams[0]?.name || 'BLUE',
          redTeam: teamById(meta.redTeamMetadata.esportsTeamId) || evTeams[1]?.name || 'RED',
          blue: mkSide(meta.blueTeamMetadata),
          red: mkSide(meta.redTeamMetadata),
        };
        setDraft(ld);

        
        return fetch(`${API}/predict`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            blue: ld.blue.map((p) => champNames[p.championId] || p.championId),
            red: ld.red.map((p) => champNames[p.championId] || p.championId),
            blueTeam: ld.blueTeam,
            redTeam: ld.redTeam,
          }),
        })
          .then((r) => r.json())
          .then((p) => setProb({ draftOnly: p.draftOnly, withTeam: p.withTeam }))
          .catch(() => setProb(null));
      })
      .catch(() => setDraft(null))
      .finally(() => setDraftLoading(false));
  };

  const leagues = LEAGUE_FILTERS;
  
  const days = useMemo(
    () => ['ALL', ...Array.from(new Set(events.map((e) => dayKey(e.startTime))))].slice(0, 8),
    [events],
  );

  const filtered = events.filter(
    (e) =>
      (leagueFilter === 'ALL' || leagueBucket(e.league.name) === leagueFilter) &&
      (dayFilter === 'ALL' || dayKey(e.startTime) === dayFilter),
  );
  const liveNow = filtered.filter((e) => e.state === 'inProgress');
  const upcoming = filtered.filter((e) => e.state !== 'inProgress');

  const groupByLeague = (list: LolEvent[]) => {
    const m = new Map<string, LolEvent[]>();
    list.forEach((e) => {
      if (!m.has(e.league.name)) m.set(e.league.name, []);
      m.get(e.league.name)!.push(e);
    });
    return Array.from(m.entries());
  };

  const chip = (label: string, activeChip: boolean, onClick: () => void) => (
    <span
      key={label}
      onClick={onClick}
      style={{
        fontSize: '11px', fontWeight: 700, letterSpacing: '1px', cursor: 'pointer',
        padding: '5px 14px', borderRadius: '2px',
        border: `1px solid ${activeChip ? C.gold : C.border}`,
        color: activeChip ? C.bgDeep : C.textMid,
        backgroundColor: activeChip ? C.gold : C.bgSlot,
        transition: 'all 0.15s', whiteSpace: 'nowrap',
      }}
    >
      {label}
    </span>
  );

  const matchRow = (ev: LolEvent) => {
    const t = fmtTime(ev.startTime);
    const isLive = ev.state === 'inProgress';
    const teams = ev.match!.teams;
    const bo = ev.match!.strategy?.count;
    return (
      <div
        key={ev.match!.id}
        className="live-row"
        onClick={() => isLive && openLiveMatch(ev)}
        style={{
          display: 'flex', alignItems: 'center', gap: '18px',
          padding: '13px 18px', backgroundColor: C.bgPanel,
          border: `1px solid ${isLive ? `${C.red}66` : C.border}`,
          borderRadius: '3px', cursor: isLive ? 'pointer' : 'default',
          transition: 'border-color 0.15s',
        }}
        title={isLive ? 'Click to view the live draft and TahModel prediction' : 'Upcoming — draft not available yet'}
      >
        <div style={{ width: '92px', flexShrink: 0 }}>
          {isLive ? (
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', color: C.redBright, fontSize: '11px', fontWeight: 700, letterSpacing: '2px' }}>
              <span style={{ width: '7px', height: '7px', borderRadius: '50%', backgroundColor: C.redBright, animation: 'livepulse 1.2s ease-in-out infinite' }} />
              LIVE
            </span>
          ) : (
            <div style={{ fontSize: '11px', color: C.textDim, lineHeight: 1.5 }}>
              <div>{t.day}</div>
              <div style={{ color: C.textMid }}>{t.time}</div>
            </div>
          )}
        </div>
        <div style={{ flex: 1, minWidth: 0, display: 'flex', alignItems: 'center', gap: '10px', fontSize: '14px' }}>
          <span style={{ color: C.goldBright, fontWeight: 700, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{teams[0]?.name || 'TBD'}</span>
          <span style={{ color: C.textDim, fontSize: '11px' }}>vs</span>
          <span style={{ color: C.goldBright, fontWeight: 700, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{teams[1]?.name || 'TBD'}</span>
        </div>
        {bo && (
          <span style={{ fontSize: '10px', letterSpacing: '1px', color: C.textDim, border: `1px solid ${C.border}`, padding: '3px 8px', borderRadius: '2px', flexShrink: 0 }}>
            BO{bo}
          </span>
        )}
        {isLive && <span style={{ color: C.gold, fontSize: '12px', flexShrink: 0 }}>›</span>}
      </div>
    );
  };

  if (selected) {
    const p = prob ? (prob.withTeam ?? prob.draftOnly) * 100 : null;
    const draftCol = (side: 'blue' | 'red') => {
      const list = side === 'blue' ? draft?.blue : draft?.red;
      const accent = side === 'blue' ? C.blueBright : C.redBright;
      const deep = side === 'blue' ? C.blueDeep : C.redDeep;
      return (
        <div style={{ flex: 1, display: 'flex', flexDirection: 'column', gap: '10px' }}>
          <div style={{ textAlign: 'center', color: accent, fontFamily: 'Georgia, serif', letterSpacing: '3px', fontSize: '13px', fontWeight: 600 }}>
            {(side === 'blue' ? draft?.blueTeam : draft?.redTeam)?.toUpperCase()}
          </div>
          {(list ?? []).map((pl, i) => (
            <div key={i} style={{ display: 'flex', alignItems: 'center', gap: '12px', flexDirection: side === 'blue' ? 'row' : 'row-reverse', backgroundColor: C.bgPanel, border: `1px solid ${C.border}`, borderLeft: side === 'blue' ? `3px solid ${accent}` : undefined, borderRight: side === 'red' ? `3px solid ${accent}` : undefined, borderRadius: '3px', padding: '8px 12px' }}>
              <div style={{ width: '46px', height: '46px', borderRadius: '2px', overflow: 'hidden', border: `1px solid ${deep}`, flexShrink: 0 }}>
                <img src={`https://ddragon.leagueoflegends.com/cdn/${gameVersion}/img/champion/${pl.championId}.png`} style={{ width: '100%', height: '100%' }} />
              </div>
              <div style={{ textAlign: side === 'blue' ? 'left' : 'right', minWidth: 0 }}>
                <div style={{ color: C.goldBright, fontSize: '13px', fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {champNames[pl.championId] || pl.championId}
                </div>
                <div style={{ color: accent, fontSize: '10px', letterSpacing: '1.5px', fontWeight: 700, marginTop: '3px' }}>
                  {ROLE_LABELS[ROLE_SORT[pl.role] ?? 0]} · <span style={{ color: C.gold }}>{pl.player?.toUpperCase()}</span>
                </div>
              </div>
            </div>
          ))}
        </div>
      );
    };

    return (
      <div className="no-scrollbar" style={{ flex: 1, overflowY: 'auto', padding: '18px 32px', display: 'flex', flexDirection: 'column', gap: '16px' }}>
        <div
          onClick={() => { setSelected(null); setDraft(null); setProb(null); }}
          style={{ cursor: 'pointer', color: C.textMid, fontSize: '11px', letterSpacing: '2px', fontWeight: 700 }}
        >
          ‹ BACK TO MATCHES
        </div>
        <div style={{ textAlign: 'center', fontFamily: 'Georgia, serif', color: C.gold, letterSpacing: '3px', fontSize: '14px' }}>
          {selected.league.name} — LIVE DRAFT
        </div>

        {p !== null && draft && (
          <div style={{ width: '100%', height: '38px', display: 'flex', position: 'relative', fontSize: '12px', fontWeight: 700, letterSpacing: '1.5px', border: `1px solid ${C.border}`, borderRadius: '3px', overflow: 'hidden' }}>
            <div style={{ width: `${p}%`, background: `linear-gradient(90deg, #0a3242, ${C.blue})`, display: 'flex', alignItems: 'center', paddingLeft: '18px', color: '#cdfafa', whiteSpace: 'nowrap', overflow: 'hidden', transition: 'width 0.5s' }}>
              {draft.blueTeam.toUpperCase()}&nbsp;<span style={{ color: '#fff' }}>{p.toFixed(1)}%</span>
            </div>
            <div style={{ width: `${100 - p}%`, background: `linear-gradient(270deg, #3c1214, ${C.red})`, display: 'flex', alignItems: 'center', justifyContent: 'flex-end', paddingRight: '18px', color: '#ffd9dc', whiteSpace: 'nowrap', overflow: 'hidden', transition: 'width 0.5s' }}>
              <span style={{ color: '#fff' }}>{(100 - p).toFixed(1)}%</span>&nbsp;{draft.redTeam.toUpperCase()}
            </div>
            <div style={{ position: 'absolute', left: `${p}%`, top: 0, bottom: 0, width: '2px', backgroundColor: C.gold }} />
          </div>
        )}
        {prob && (
          <div style={{ textAlign: 'center', fontSize: '10px', letterSpacing: '2px', color: C.textDim }}>
            DRAFT ONLY: {(prob.draftOnly * 100).toFixed(1)}% · WITH TEAM STRENGTH: {(prob.withTeam * 100).toFixed(1)}% (BLUE)
          </div>
        )}

        {draftLoading && (
          <div style={{ textAlign: 'center', color: C.gold, letterSpacing: '3px', fontSize: '12px', fontFamily: 'Georgia, serif', padding: '40px 0' }}>
            LOADING DRAFT...
          </div>
        )}
        {!draftLoading && !draft && (
          <div style={{ textAlign: 'center', color: C.textDim, fontSize: '12px', letterSpacing: '1px', padding: '40px 0' }}>
            Draft data not available for this game yet.
          </div>
        )}
        {draft && (
          <div style={{ display: 'flex', gap: '32px', maxWidth: '900px', width: '100%', margin: '0 auto' }}>
            {draftCol('blue')}
            {draftCol('red')}
          </div>
        )}
      </div>
    );
  }


  return (
    <div style={{ flex: 1, display: 'flex', minHeight: 0 }}>
      {/* League sidebar */}
      <div style={{ width: '190px', borderRight: `1px solid ${C.border}`, padding: '18px 14px', display: 'flex', flexDirection: 'column', gap: '4px', flexShrink: 0 }}>
        <div style={{ fontSize: '10px', letterSpacing: '3px', color: C.textDim, fontWeight: 700, marginBottom: '8px' }}>LEAGUE</div>
        <div className="no-scrollbar" style={{ overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: '2px', flex: 1 }}>
          {leagues.map((l) => (
            <div
              key={l}
              onClick={() => setLeagueFilter(l)}
              style={{
                padding: '8px 12px', fontSize: '12px', fontWeight: 700, letterSpacing: '1.5px',
                color: leagueFilter === l ? C.gold : C.textMid, cursor: 'pointer',
                backgroundColor: leagueFilter === l ? C.bgSlot : 'transparent',
                borderLeft: leagueFilter === l ? `2px solid ${C.gold}` : '2px solid transparent',
                whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis',
              }}
            >
              {l.toUpperCase()}
            </div>
          ))}
        </div>
        <div
          onClick={loadSchedule}
          style={{ marginTop: '10px', textAlign: 'center', fontSize: '10px', letterSpacing: '2px', color: C.textMid, fontWeight: 700, cursor: 'pointer', border: `1px solid ${C.border}`, borderRadius: '2px', padding: '8px 0', backgroundColor: C.bgSlot }}
        >
          ⟳ REFRESH
        </div>
      </div>

      {/* Match list */}
      <div className="no-scrollbar" style={{ flex: 1, overflowY: 'auto', padding: '18px 28px', display: 'flex', flexDirection: 'column', gap: '18px' }}>
        <div className="no-scrollbar" style={{ display: 'flex', gap: '8px', overflowX: 'auto', paddingBottom: '2px' }}>
          {days.map((d) => chip(d === 'ALL' ? 'All' : d, dayFilter === d, () => setDayFilter(d)))}
        </div>

        {loading && (
          <div style={{ textAlign: 'center', color: C.gold, letterSpacing: '3px', fontSize: '12px', fontFamily: 'Georgia, serif', padding: '40px 0' }}>
            LOADING MATCHES...
          </div>
        )}
        {error && <div style={{ color: C.redBright, fontSize: '12px' }}>{error}</div>}

        {!loading && liveNow.length > 0 && (
          <>
            <div style={{ fontSize: '11px', letterSpacing: '3px', color: C.redBright, fontWeight: 700, borderBottom: `1px solid ${C.border}`, paddingBottom: '6px' }}>LIVE NOW</div>
            {groupByLeague(liveNow).map(([lg, evs]) => (
              <div key={`live-${lg}`} style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <div style={{ color: C.gold, fontSize: '12px', fontWeight: 700, letterSpacing: '2px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <span style={{ width: '6px', height: '6px', borderRadius: '50%', backgroundColor: C.gold }} />{lg.toUpperCase()}
                </div>
                {evs.map(matchRow)}
              </div>
            ))}
          </>
        )}

        {!loading && (
          <>
            <div style={{ fontSize: '11px', letterSpacing: '3px', color: C.textDim, fontWeight: 700, borderBottom: `1px solid ${C.border}`, paddingBottom: '6px' }}>UPCOMING</div>
            {upcoming.length === 0 && !error && (
              <div style={{ color: C.textDim, fontSize: '12px', letterSpacing: '1px' }}>No upcoming matches for this filter.</div>
            )}
            {groupByLeague(upcoming).map(([lg, evs]) => (
              <div key={`up-${lg}`} style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <div style={{ color: C.gold, fontSize: '12px', fontWeight: 700, letterSpacing: '2px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <span style={{ width: '6px', height: '6px', borderRadius: '50%', backgroundColor: C.gold }} />{lg.toUpperCase()}
                </div>
                {evs.map(matchRow)}
              </div>
            ))}
          </>
        )}
      </div>
    </div>
  );
}