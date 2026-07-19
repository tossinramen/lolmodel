import { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import {
  API, C, ROLE_LABELS, findH2HMarket, teamsAlike, kellyFromPrice, marketTag,
} from './shared';
import type { Champion, PolyMarket } from './shared';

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
interface LivePlayer {
  championId: string;
  player: string;
  role: string;
  participantId: number;
}
interface LiveDraft {
  blueTeam: string;
  redTeam: string;
  blue: LivePlayer[];
  red: LivePlayer[];
}

interface PlayerStats {
  level?: number;
  kills?: number;
  deaths?: number;
  assists?: number;
  creepScore?: number;
  currentHealth?: number;
  maxHealth?: number;
  totalGold?: number;
  items?: number[];
}
interface TeamStats {
  totalKills: number;
  towers: number;
  inhibitors: number;
  barons: number;
  dragons: string[];
  totalGold: number;
}
interface LiveStats {
  blue: TeamStats;
  red: TeamStats;
  players: Record<number, PlayerStats>;
  gameState?: string;
}

/* In-game win probability: model prior blended with the live game state.
   The prior's weight fades as the game progresses (total gold ~ game time);
   gold lead dominates, objectives add on top. */
function logit(p: number): number {
  const q = Math.max(1e-4, Math.min(1 - 1e-4, p));
  return Math.log(q / (1 - q));
}
function liveWinProb(prior: number, s: LiveStats): number {
  const totalGold = s.blue.totalGold + s.red.totalGold;
  const zState =
    (s.blue.totalGold - s.red.totalGold) / (0.028 * totalGold + 2600) +
    0.12 * (s.blue.towers - s.red.towers) +
    0.30 * (s.blue.inhibitors - s.red.inhibitors) +
    0.35 * (s.blue.barons - s.red.barons) +
    0.08 * (s.blue.dragons.length - s.red.dragons.length) +
    0.015 * (s.blue.totalKills - s.red.totalKills);
  const wPrior = Math.min(1, Math.max(0.15, 1 - totalGold / 160000));
  return 1 / (1 + Math.exp(-(wPrior * logit(prior) + zState)));
}

const ROLE_SORT: Record<string, number> = { top: 0, jungle: 1, mid: 2, bottom: 3, support: 4 };

const LEAGUE_FILTERS = ['ALL', 'Internationals', 'LCK', 'LPL', 'LEC', 'LCS', 'LCP', 'Other'];
function leagueBucket(name: string): string {
  const n = name.toLowerCase();
  if (['msi', 'mid-season', 'world', 'ewc', 'esports world cup', 'first stand'].some((k) => n.includes(k))) return 'Internationals';
  if (n.includes('lck')) return 'LCK';
  if (n.includes('lpl')) return 'LPL';
  if (n.includes('lec')) return 'LEC';
  if (n.includes('lcs') || n.includes('lta')) return 'LCS';
  if (n.includes('lcp')) return 'LCP';
  return 'Other';
}

/* Tier-1 leagues always sort to the top of the page:
   EWC / internationals, then LCK, LPL, LCS, LEC, LCP. */
function leaguePriority(name: string): number {
  const n = name.toLowerCase();
  if (/challengers|academy|hitpoint/.test(n)) return 99;
  if (['esports world cup', 'ewc', 'msi', 'mid-season', 'world', 'first stand'].some((k) => n.includes(k))) return 0;
  if (n.includes('lck')) return 1;
  if (n.includes('lpl')) return 2;
  if (n.includes('lcs') || n.includes('lta north')) return 3;
  if (n.includes('lec')) return 4;
  if (n.includes('lcp')) return 5;
  return 99;
}
const isTier1 = (name: string) => leaguePriority(name) < 99;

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

const fmtK = (g?: number | null) => (g == null ? '—' : `${(g / 1000).toFixed(1)}k`);


function feedStartingTime(delaySec = 60): string {
  const d = new Date(Date.now() - delaySec * 1000);
  d.setMilliseconds(0);
  d.setSeconds(d.getSeconds() - (d.getSeconds() % 10));
  return d.toISOString();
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
    <div style={{ width: '100%', height: '36px', display: 'flex', position: 'relative', fontSize: '12px', fontWeight: 700, letterSpacing: '1.5px', border: `1px solid ${C.border}`, borderRadius: '3px', overflow: 'hidden', opacity: dim ? 0.45 : 1, transition: 'opacity 0.3s' }}>
      <div style={{ width: `${prob}%`, background: `linear-gradient(90deg, #0a3242, ${C.blue})`, display: 'flex', alignItems: 'center', paddingLeft: '18px', transition: 'width 0.5s ease-out', color: '#cdfafa', whiteSpace: 'nowrap', overflow: 'hidden' }}>
        {leftLabel}&nbsp;<span style={{ color: '#fff' }}>{prob.toFixed(1)}%</span>
      </div>
      <div style={{ width: `${100 - prob}%`, background: `linear-gradient(270deg, #3c1214, ${C.red})`, display: 'flex', alignItems: 'center', justifyContent: 'flex-end', paddingRight: '18px', transition: 'width 0.5s ease-out', color: '#ffd9dc', whiteSpace: 'nowrap', overflow: 'hidden' }}>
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

export default function LivePage({ active }: { active: boolean }) {
  const [events, setEvents] = useState<LolEvent[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [leagueFilter, setLeagueFilter] = useState('ALL');
  const [dayFilter, setDayFilter] = useState('ALL');
  const [selected, setSelected] = useState<LolEvent | null>(null);
  const [draft, setDraft] = useState<LiveDraft | null>(null);
  const [draftLoading, setDraftLoading] = useState(false);
  const [prob, setProb] = useState<{
    draftOnly: number;
    withTeam: number;
    expDuration?: number | null;
    expKills?: number | null;
  } | null>(null);
  const [gameVersion, setGameVersion] = useState('');
  const [champNames, setChampNames] = useState<Record<string, string>>({});
  const [loaded, setLoaded] = useState(false);
  const [gameId, setGameId] = useState<string | null>(null);
  const [stats, setStats] = useState<LiveStats | null>(null);
  const [poly, setPoly] = useState<{ mkt: PolyMarket; blueIdx: number } | null>(null);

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


  const feedDelay = useRef(60);

  const loadStats = useCallback((gid: string) => {
    const ts = feedStartingTime(feedDelay.current);
    Promise.all([
      fetch(`${FEED}/window/${gid}?startingTime=${ts}`).then((r) => (r.ok ? r.json() : null)).catch(() => null),
      fetch(`${FEED}/details/${gid}?startingTime=${ts}`).then((r) => (r.ok ? r.json() : null)).catch(() => null),
    ]).then(([win, det]) => {
      const frame = win?.frames?.[win.frames.length - 1];
      if (!frame) {
        // Feed lags realtime by a variable amount — back off and retry.
        feedDelay.current = Math.min(feedDelay.current + 15, 300);
        return;
      }
      const detFrame = det?.frames?.[det.frames.length - 1];

      const players: Record<number, PlayerStats> = {};
      const collect = (side: any) => {
        (side?.participants ?? []).forEach((p: any) => {
          players[p.participantId] = {
            level: p.level,
            kills: p.kills,
            deaths: p.deaths,
            assists: p.assists,
            creepScore: p.creepScore,
            currentHealth: p.currentHealth,
            maxHealth: p.maxHealth,
            totalGold: p.totalGold,
            items: [],
          };
        });
      };
      collect(frame.blueTeam);
      collect(frame.redTeam);

      (detFrame?.participants ?? []).forEach((p: any) => {
        const tgt = players[p.participantId];
        if (!tgt) return;
        tgt.items = p.items ?? [];
        if (p.totalGoldEarned != null) tgt.totalGold = p.totalGoldEarned;
      });

      const teamOf = (t: any): TeamStats => ({
        totalKills: t?.totalKills ?? 0,
        towers: t?.towers ?? 0,
        inhibitors: t?.inhibitors ?? 0,
        barons: t?.barons ?? 0,
        dragons: t?.dragons ?? [],
        totalGold: t?.totalGold ?? 0,
      });

      setStats({
        blue: teamOf(frame.blueTeam),
        red: teamOf(frame.redTeam),
        players,
        gameState: frame.gameState,
      });
    }).catch(() => {});
  }, []);


  useEffect(() => {
    if (!gameId) return;
    loadStats(gameId);
    const t = window.setInterval(() => loadStats(gameId), 5000);
    return () => window.clearInterval(t);
  }, [gameId, loadStats]);

  const openLiveMatch = (ev: LolEvent) => {
    setSelected(ev);
    setDraft(null);
    setProb(null);
    setStats(null);
    setGameId(null);
    setPoly(null);
    feedDelay.current = 60;
    setDraftLoading(true);

    fetch(`${LOLESPORTS}/getEventDetails?hl=en-US&id=${ev.match!.id}`, { headers: HEADERS })
      .then((r) => r.json())
      .then(async (d) => {
        const games = d?.data?.event?.match?.games ?? [];
        const game = games.find((g: any) => g.state === 'inProgress') ?? games[games.length - 1];
        if (!game) throw new Error('no game');
        let win = await fetch(`${FEED}/window/${game.id}?startingTime=${feedStartingTime()}`)
          .then((r) => (r.ok ? r.json() : null))
          .catch(() => null);
        if (!win?.gameMetadata) {
          // fallback: no timestamp (works for finished games / replays)
          win = await fetch(`${FEED}/window/${game.id}`).then((r) => r.json());
        }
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
              participantId: p.participantId,
            }))
            .sort((a, b) => (ROLE_SORT[a.role] ?? 9) - (ROLE_SORT[b.role] ?? 9));

        const ld: LiveDraft = {
          blueTeam: teamById(meta.blueTeamMetadata.esportsTeamId) || evTeams[0]?.name || 'BLUE',
          redTeam: teamById(meta.redTeamMetadata.esportsTeamId) || evTeams[1]?.name || 'RED',
          blue: mkSide(meta.blueTeamMetadata),
          red: mkSide(meta.redTeamMetadata),
        };
        setDraft(ld);
        setGameId(game.id);

        // Polymarket odds for THIS game (prefers the "Game N Winner" market)
        const gameN = (game as any).number ?? (games.indexOf(game) + 1);
        fetch(`${API}/poly/markets?game=lol`)
          .then((r) => r.json())
          .then((pm) => {
            const mkt = findH2HMarket((pm.markets ?? []) as PolyMarket[],
              ld.blueTeam, ld.redTeam, gameN);
            if (mkt) {
              const bi = Math.max(
                mkt.outcomes.findIndex((o) => teamsAlike(o, ld.blueTeam)), 0);
              setPoly({ mkt, blueIdx: bi });
            }
          })
          .catch(() => {});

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
          .then((p) => setProb({
            draftOnly: p.draftOnly,
            withTeam: p.withTeam,
            expDuration: p.expDuration ?? null,
            expKills: p.expKills ?? null,
          }))
          .catch(() => setProb(null));
      })
      .catch(() => setDraft(null))
      .finally(() => setDraftLoading(false));
  };

  const closeMatch = () => {
    setSelected(null);
    setDraft(null);
    setProb(null);
    setStats(null);
    setGameId(null);
    setPoly(null);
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
  // Tier-1 leagues pin to the top of the page (live first, then by league rank),
  // even when lower-tier matches are live.
  const tier1 = filtered
    .filter((e) => isTier1(e.league.name))
    .sort((a, b) => {
      const la = a.state === 'inProgress' ? 0 : 1;
      const lb = b.state === 'inProgress' ? 0 : 1;
      if (la !== lb) return la - lb;
      const pa = leaguePriority(a.league.name);
      const pb = leaguePriority(b.league.name);
      if (pa !== pb) return pa - pb;
      return new Date(a.startTime).getTime() - new Date(b.startTime).getTime();
    });
  const rest = filtered.filter((e) => !isTier1(e.league.name));
  const liveNow = rest.filter((e) => e.state === 'inProgress');
  const upcoming = rest.filter((e) => e.state !== 'inProgress');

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
    const pd = prob ? prob.draftOnly * 100 : null;
    const pt = prob ? prob.withTeam * 100 : null;
    const prior = prob?.withTeam ?? prob?.draftOnly ?? 0.5;
    const liveP = stats ? liveWinProb(prior, stats) * 100 : null;

    /* ---- team objectives strip ---- */
    const objCell = (label: string, value: string | number, title?: string) => (
      <div key={label} title={title} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '3px', minWidth: '52px' }}>
        <span style={{ fontSize: '14px', fontWeight: 700, color: C.goldBright }}>{value}</span>
        <span style={{ fontSize: '8px', letterSpacing: '2px', color: C.textDim, fontWeight: 700 }}>{label}</span>
      </div>
    );

    const objSide = (t: TeamStats, side: 'blue' | 'red') => {
      const cells = [
        objCell('KILLS', t.totalKills),
        objCell('TOWERS', t.towers),
        objCell('INHIB', t.inhibitors),
        objCell('DRAKES', t.dragons.length, t.dragons.length ? t.dragons.join(', ') : undefined),
        objCell('BARONS', t.barons),
        objCell('GOLD', fmtK(t.totalGold)),
      ];
      return (
        <div style={{ display: 'flex', gap: '6px', flexDirection: side === 'blue' ? 'row' : 'row-reverse', flex: 1, justifyContent: side === 'blue' ? 'flex-start' : 'flex-start' }}>
          {cells}
        </div>
      );
    };

    const goldDiff = stats ? stats.blue.totalGold - stats.red.totalGold : 0;


    const statCell = (label: string, value: string, width: string, color: string = C.goldBright) => (
      <div style={{ width, flexShrink: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '2px' }}>
        <span style={{ fontSize: '12px', fontWeight: 700, color, whiteSpace: 'nowrap' }}>{value}</span>
        <span style={{ fontSize: '7px', letterSpacing: '1.5px', color: C.textDim, fontWeight: 700 }}>{label}</span>
      </div>
    );

    const healthBar = (ps?: PlayerStats) => {
      const cur = ps?.currentHealth ?? null;
      const max = ps?.maxHealth ?? null;
      const pct = cur != null && max ? Math.max(0, Math.min(100, (cur / max) * 100)) : null;
      const dead = pct === 0;
      const barColor = pct == null ? C.border : dead ? C.redDeep : pct < 35 ? C.gold : '#2ecc71';
      return (
        <div style={{ width: '86px', flexShrink: 0, display: 'flex', flexDirection: 'column', gap: '3px' }}>
          <div style={{ width: '100%', height: '6px', backgroundColor: C.bgDeep, borderRadius: '2px', overflow: 'hidden', border: `1px solid ${C.border}` }}>
            {pct != null && (
              <div style={{ width: `${pct}%`, height: '100%', backgroundColor: barColor, transition: 'width 0.4s ease-out' }} />
            )}
          </div>
          <span style={{ fontSize: '8px', color: dead ? C.redBright : C.textDim, letterSpacing: '0.5px', textAlign: 'center' }}>
            {pct == null ? '—' : dead ? 'DEAD' : `${cur} / ${max}`}
          </span>
        </div>
      );
    };

    const itemRow = (ps?: PlayerStats, align: 'left' | 'right' = 'left') => {
      const items = ps?.items ?? [];
      const slots = Array.from({ length: 7 }, (_, i) => items[i] ?? null);
      return (
        <div style={{ display: 'flex', gap: '3px', marginTop: '4px', justifyContent: align === 'left' ? 'flex-start' : 'flex-end' }}>
          {slots.map((it, i) => (
            <div key={i} style={{ width: '18px', height: '18px', borderRadius: '2px', overflow: 'hidden', border: `1px solid ${C.border}`, backgroundColor: C.bgDeep, flexShrink: 0 }}>
              {it != null && (
                <img
                  src={`https://ddragon.leagueoflegends.com/cdn/${gameVersion}/img/item/${it}.png`}
                  style={{ width: '100%', height: '100%' }}
                  onError={(e) => { (e.target as HTMLImageElement).style.display = 'none'; }}
                />
              )}
            </div>
          ))}
        </div>
      );
    };

    const headerRow = (side: 'blue' | 'red') => (
      <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexDirection: side === 'blue' ? 'row' : 'row-reverse', padding: '0 12px' }}>
        <div style={{ width: '46px', flexShrink: 0 }} />
        <div style={{ flex: 1 }} />
        <span style={{ width: '58px', flexShrink: 0, textAlign: 'center', fontSize: '8px', letterSpacing: '2px', color: C.textDim, fontWeight: 700 }}>K/D/A</span>
        <span style={{ width: '34px', flexShrink: 0, textAlign: 'center', fontSize: '8px', letterSpacing: '2px', color: C.textDim, fontWeight: 700 }}>CS</span>
        <span style={{ width: '40px', flexShrink: 0, textAlign: 'center', fontSize: '8px', letterSpacing: '2px', color: C.textDim, fontWeight: 700 }}>GOLD</span>
        <span style={{ width: '44px', flexShrink: 0, textAlign: 'center', fontSize: '8px', letterSpacing: '2px', color: C.textDim, fontWeight: 700 }}>+/-</span>
        <span style={{ width: '86px', flexShrink: 0, textAlign: 'center', fontSize: '8px', letterSpacing: '2px', color: C.textDim, fontWeight: 700 }}>HEALTH</span>
      </div>
    );

    const draftCol = (side: 'blue' | 'red') => {
      const list = side === 'blue' ? draft?.blue : draft?.red;
      const accent = side === 'blue' ? C.blueBright : C.redBright;
      const deep = side === 'blue' ? C.blueDeep : C.redDeep;
      return (
        <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: '8px' }}>
          <div style={{ textAlign: 'center', color: accent, fontFamily: 'Georgia, serif', letterSpacing: '3px', fontSize: '13px', fontWeight: 600 }}>
            {(side === 'blue' ? draft?.blueTeam : draft?.redTeam)?.toUpperCase()}
          </div>
          {stats && headerRow(side)}
          {(list ?? []).map((pl, i) => {
            const ps = stats?.players[pl.participantId];
            const kda = ps && ps.kills != null ? `${ps.kills}/${ps.deaths}/${ps.assists}` : '—';
            const oppList = side === 'blue' ? draft?.red : draft?.blue;
            const opp = stats?.players[oppList?.[i]?.participantId ?? -1];
            const gd = ps?.totalGold != null && opp?.totalGold != null ? ps.totalGold - opp.totalGold : null;
            const gdStr = gd == null ? '—' : `${gd > 0 ? '+' : ''}${(gd / 1000).toFixed(1)}k`;
            const gdColor = gd == null || gd === 0 ? C.textMid : gd > 0 ? '#2ecc71' : C.redBright;
            return (
              <div key={i} style={{ display: 'flex', alignItems: 'center', gap: '10px', flexDirection: side === 'blue' ? 'row' : 'row-reverse', backgroundColor: C.bgPanel, border: `1px solid ${C.border}`, borderLeft: side === 'blue' ? `3px solid ${accent}` : undefined, borderRight: side === 'red' ? `3px solid ${accent}` : undefined, borderRadius: '3px', padding: '8px 12px' }}>
                <div style={{ position: 'relative', width: '46px', height: '46px', borderRadius: '2px', overflow: 'hidden', border: `1px solid ${deep}`, flexShrink: 0 }}>
                  <img src={`https://ddragon.leagueoflegends.com/cdn/${gameVersion}/img/champion/${pl.championId}.png`} style={{ width: '100%', height: '100%' }} />
                  {ps?.level != null && (
                    <span style={{ position: 'absolute', bottom: 0, right: 0, fontSize: '8px', fontWeight: 700, color: C.goldBright, backgroundColor: 'rgba(1,10,19,0.85)', padding: '1px 3px', borderTopLeftRadius: '2px' }}>
                      {ps.level}
                    </span>
                  )}
                </div>
                <div style={{ textAlign: side === 'blue' ? 'left' : 'right', minWidth: 0, flex: 1 }}>
                  <div style={{ color: C.goldBright, fontSize: '13px', fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                    {champNames[pl.championId] || pl.championId}
                  </div>
                  <div style={{ color: accent, fontSize: '10px', letterSpacing: '1.5px', fontWeight: 700, marginTop: '3px' }}>
                    {ROLE_LABELS[ROLE_SORT[pl.role] ?? 0]} · <span style={{ color: C.gold }}>{pl.player?.toUpperCase()}</span>
                  </div>
                  {stats && itemRow(ps, side === 'blue' ? 'left' : 'right')}
                </div>
                {stats && (
                  <>
                    {statCell('K/D/A', kda, '58px')}
                    {statCell('CS', ps?.creepScore != null ? String(ps.creepScore) : '—', '34px')}
                    {statCell('GOLD', fmtK(ps?.totalGold), '40px')}
                    {statCell('+/-', gdStr, '44px', gdColor)}
                    {healthBar(ps)}
                  </>
                )}
              </div>
            );
          })}
        </div>
      );
    };

    return (
      <div className="no-scrollbar" style={{ flex: 1, overflowY: 'auto', padding: '18px 32px', display: 'flex', flexDirection: 'column', gap: '14px' }}>
        <div
          onClick={closeMatch}
          style={{ cursor: 'pointer', color: C.textMid, fontSize: '11px', letterSpacing: '2px', fontWeight: 700 }}
        >
          ‹ BACK TO MATCHES
        </div>
        <div style={{ textAlign: 'center', fontFamily: 'Georgia, serif', color: C.gold, letterSpacing: '3px', fontSize: '14px' }}>
          {selected.league.name} — LIVE DRAFT
        </div>

        {/* Live win probability — pregame model prior blended with the game state */}
        {liveP !== null && draft && (
          <div style={{ maxWidth: '1200px', width: '100%', margin: '0 auto' }}>
            <WinBar
              prob={liveP}
              leftLabel={draft.blueTeam.toUpperCase()}
              rightLabel={draft.redTeam.toUpperCase()}
              centerLabel={
                stats?.gameState === 'finished' ? 'LIVE WIN PROBABILITY — GAME OVER'
                : stats?.gameState === 'paused' ? 'LIVE WIN PROBABILITY — PAUSED'
                : 'LIVE WIN PROBABILITY'
              }
            />
          </div>
        )}
        {!draftLoading && draft && !stats && (
          <div style={{ textAlign: 'center', color: C.textDim, fontSize: '10px', letterSpacing: '2px', fontWeight: 700 }}>
            CONNECTING TO LIVE STATS FEED…
          </div>
        )}

        {pd !== null && draft && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: '6px', maxWidth: '1200px', width: '100%', margin: '0 auto' }}>
            <WinBar prob={pd} leftLabel="BLUE SIDE" rightLabel="RED SIDE" centerLabel="DRAFT ONLY" />
            <WinBar
              prob={pt ?? pd}
              leftLabel={draft.blueTeam.toUpperCase()}
              rightLabel={draft.redTeam.toUpperCase()}
              centerLabel="WITH TEAM STRENGTH"
              dim={pt === null}
            />
            {(prob?.expDuration != null || prob?.expKills != null) && (
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '36px', padding: '6px 0', fontSize: '11px', letterSpacing: '1.5px', color: C.textMid, borderBottom: `1px solid ${C.border}` }}>
                {prob?.expDuration != null && (
                  <span>
                    EXPECTED GAME LENGTH{' '}
                    <span style={{ color: C.goldBright, fontWeight: 700, letterSpacing: '0.5px' }}>
                      {`${Math.floor(Math.round(prob.expDuration * 60) / 60)}:${String(Math.round(prob.expDuration * 60) % 60).padStart(2, '0')}`}
                    </span>
                  </span>
                )}
                {prob?.expKills != null && (
                  <span>
                    EXPECTED KILLS{' '}
                    <span style={{ color: C.goldBright, fontWeight: 700, letterSpacing: '0.5px' }}>{prob.expKills.toFixed(1)}</span>
                  </span>
                )}
              </div>
            )}
            {prob && poly && (() => {
              const pBlue = prob.withTeam;
              const sides = [
                { label: draft.blueTeam, color: C.blueBright, price: poly.mkt.prices[poly.blueIdx], p: pBlue },
                { label: draft.redTeam, color: C.redBright, price: poly.mkt.prices[1 - poly.blueIdx], p: 1 - pBlue },
              ].map((s) => ({ ...s, ...kellyFromPrice(s.p, s.price) }))
                .sort((a, b) => b.edge - a.edge);
              const best = sides[0];
              const play = best.edge >= 0.02 && best.units >= 0.1;
              return (
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '24px', padding: '6px 0', fontSize: '11px', letterSpacing: '1.5px', color: C.textMid, borderBottom: `1px solid ${C.border}` }}>
                  <span>
                    POLY {marketTag(poly.mkt)}{' '}
                    <span style={{ color: C.blueBright, fontWeight: 700 }}>{Math.round(poly.mkt.prices[poly.blueIdx] * 100)}¢</span>
                    <span style={{ color: C.textDim }}> / </span>
                    <span style={{ color: C.redBright, fontWeight: 700 }}>{Math.round(poly.mkt.prices[1 - poly.blueIdx] * 100)}¢</span>
                  </span>
                  {play ? (
                    <span>
                      KELLY: BET <span style={{ color: best.color, fontWeight: 700 }}>{best.label.toUpperCase()}</span>{' '}
                      <span style={{ color: C.gold, fontWeight: 700 }}>{best.units.toFixed(1)}u</span>
                      {' '}· edge +{(best.edge * 100).toFixed(1)}%
                    </span>
                  ) : (
                    <span style={{ color: C.textDim }}>KELLY: SKIP · best edge {(best.edge * 100).toFixed(1)}%</span>
                  )}
                </div>
              );
            })()}
          </div>
        )}

        {/* Team objectives */}
        {stats && draft && (
          <div style={{ display: 'flex', alignItems: 'center', gap: '20px', maxWidth: '1200px', width: '100%', margin: '0 auto', backgroundColor: C.bgPanel, border: `1px solid ${C.border}`, borderLeft: `3px solid ${C.blueBright}`, borderRight: `3px solid ${C.redBright}`, borderRadius: '3px', padding: '10px 18px' }}>
            {objSide(stats.blue, 'blue')}
            <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: '2px', flexShrink: 0 }}>
              <span style={{ fontSize: '8px', letterSpacing: '3px', color: C.textDim, fontWeight: 700 }}>OBJECTIVES</span>
              <span style={{ fontSize: '11px', fontWeight: 700, color: goldDiff === 0 ? C.textMid : goldDiff > 0 ? C.blueBright : C.redBright }}>
                {goldDiff === 0 ? 'EVEN' : `${goldDiff > 0 ? 'BLUE' : 'RED'} +${fmtK(Math.abs(goldDiff))}`}
              </span>
            </div>
            {objSide(stats.red, 'red')}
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
          <div style={{ display: 'flex', gap: '24px', maxWidth: '1200px', width: '100%', margin: '0 auto' }}>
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

        {!loading && tier1.length > 0 && (
          <>
            <div style={{ fontSize: '11px', letterSpacing: '3px', color: C.gold, fontWeight: 700, borderBottom: `1px solid ${C.border}`, paddingBottom: '6px' }}>TIER 1</div>
            {groupByLeague(tier1).map(([lg, evs]) => (
              <div key={`t1-${lg}`} style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                <div style={{ color: C.gold, fontSize: '12px', fontWeight: 700, letterSpacing: '2px', display: 'flex', alignItems: 'center', gap: '8px' }}>
                  <span style={{ width: '6px', height: '6px', borderRadius: '50%', backgroundColor: C.gold }} />{lg.toUpperCase()}
                </div>
                {evs.map(matchRow)}
              </div>
            ))}
          </>
        )}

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
