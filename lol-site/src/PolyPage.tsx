import { useState, useEffect, useCallback, useRef } from 'react';
import { API, C, findH2HMarket, teamsAlike } from './shared';
import type { Champion, PolyMarket } from './shared';

const LOLESPORTS = 'https://esports-api.lolesports.com/persisted/gw';
const FEED = 'https://feed.lolesports.com/livestats/v1';
const LOL_KEY = '0TvQnueqKa5mxJntVWt0w4LpLfEkrV1Ta8rQBb9Z';
const HEADERS = { 'x-api-key': LOL_KEY };

interface Trade {
  id: string; ts: string; marketId: string; game: string; title: string;
  side: string; price: number; modelProb: number; edge: number;
  stakeU: number; auto: boolean; matchId?: string | null;
  note?: string | null; status: 'open' | 'won' | 'lost' | 'void';
}
interface Summary {
  n: number; open: number; wins: number; losses: number;
  stakedUsd: number; pnlUsd: number; roi: number;
}

const cents = (p: number) => `${Math.round(p * 100)}¢`;
const usd = (v: number) => `${v < 0 ? '-' : ''}$${Math.abs(v).toFixed(0)}`;

// half-Kelly units for buying a binary outcome at `price` with belief `p`
function kellyUnits(p: number, price: number): number {
  const f = (p - price) / (1 - price);
  return Math.min((Math.max(f, 0) * 100) / 2, 3);
}

const EDGE_MIN = 0.04;

export default function PolyPage({ active }: { active: boolean }) {
  const [game, setGame] = useState<'lol' | 'dota'>('lol');
  const [markets, setMarkets] = useState<PolyMarket[]>([]);
  const [mLoading, setMLoading] = useState(false);
  const [mError, setMError] = useState('');
  const [trades, setTrades] = useState<Trade[]>([]);
  const [summary, setSummary] = useState<Summary | null>(null);
  const [autoTrade, setAutoTrade] = useState(true);
  const [log, setLog] = useState<string[]>([]);
  const champNamesRef = useRef<Record<string, string>>({});
  const scanBusy = useRef(false);
  const tradesRef = useRef<Trade[]>([]);
  tradesRef.current = trades;

  const addLog = useCallback((line: string) => {
    const t = new Date().toLocaleTimeString(undefined, { hour12: false });
    setLog((l) => [`${t}  ${line}`, ...l].slice(0, 40));
  }, []);

  useEffect(() => {
    fetch('https://ddragon.leagueoflegends.com/api/versions.json')
      .then((r) => r.json())
      .then((v) => fetch(`https://ddragon.leagueoflegends.com/cdn/${v[0]}/data/en_US/champion.json`))
      .then((r) => r.json())
      .then((data) => {
        const names: Record<string, string> = {};
        (Object.values(data.data) as Champion[]).forEach((c) => { names[c.id] = c.name; });
        champNamesRef.current = names;
      })
      .catch(() => {});
  }, []);

  const loadMarkets = useCallback((g: 'lol' | 'dota') => {
    setMLoading(true);
    setMError('');
    fetch(`${API}/poly/markets?game=${g}`)
      .then((r) => r.json())
      .then((d) => {
        setMarkets(d.markets ?? []);
        if (d.error) setMError('Polymarket unreachable — showing nothing.');
      })
      .catch(() => setMError('Model server offline (start uvicorn on :8000).'))
      .finally(() => setMLoading(false));
  }, []);

  const loadTrades = useCallback(() => {
    fetch(`${API}/paper/trades`)
      .then((r) => r.json())
      .then((d) => { setTrades(d.trades ?? []); setSummary(d.summary ?? null); })
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!active) return;
    loadMarkets(game);
    loadTrades();
    const t = window.setInterval(() => { loadMarkets(game); loadTrades(); }, 60000);
    return () => window.clearInterval(t);
  }, [active, game, loadMarkets, loadTrades]);

  const placeTrade = useCallback((body: {
    marketId: string; game: string; title: string; side: string;
    price: number; modelProb: number; stakeU: number; auto: boolean;
    matchId?: string | null; note?: string | null;
  }) => fetch(`${API}/paper/trade`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }).then((r) => r.json()), []);

  /* ---- auto paper-trading: live LoL games with a complete draft ---- */
  const scanLive = useCallback(async () => {
    if (scanBusy.current || Object.keys(champNamesRef.current).length === 0) return;
    scanBusy.current = true;
    try {
      const live = await fetch(`${LOLESPORTS}/getLive?hl=en-US`, { headers: HEADERS })
        .then((r) => r.json()).catch(() => null);
      const events = (live?.data?.schedule?.events ?? []).filter(
        (e: any) => e.match && e.state === 'inProgress',
      );
      for (const ev of events) {
        const det = await fetch(`${LOLESPORTS}/getEventDetails?hl=en-US&id=${ev.match.id}`, { headers: HEADERS })
          .then((r) => r.json()).catch(() => null);
        const games = det?.data?.event?.match?.games ?? [];
        const g = games.find((x: any) => x.state === 'inProgress');
        if (!g) continue;
        if (tradesRef.current.some((t) => t.matchId === g.id)) continue;
        const win = await fetch(`${FEED}/window/${g.id}`).then((r) => (r.ok ? r.json() : null)).catch(() => null);
        const meta = win?.gameMetadata;
        if (!meta) continue;
        const bluePs = meta.blueTeamMetadata?.participantMetadata ?? [];
        const redPs = meta.redTeamMetadata?.participantMetadata ?? [];
        if (bluePs.length < 5 || redPs.length < 5) continue;
        const names = champNamesRef.current;
        const blue = bluePs.map((p: any) => names[p.championId] || p.championId);
        const red = redPs.map((p: any) => names[p.championId] || p.championId);
        if (blue.some((c: string) => !c) || red.some((c: string) => !c)) continue;

        const evTeams = det?.data?.event?.match?.teams ?? ev.match.teams ?? [];
        const teamById = (id: string) => evTeams.find((t: any) => String(t.id) === String(id))?.name || '';
        const blueTeam = teamById(meta.blueTeamMetadata.esportsTeamId) || evTeams[0]?.name || '';
        const redTeam = teamById(meta.redTeamMetadata.esportsTeamId) || evTeams[1]?.name || '';

        const gameN = (g as any).number ?? null;
        const mkt = findH2HMarket(markets, blueTeam, redTeam, gameN);
        if (!mkt) { addLog(`no market for ${blueTeam} vs ${redTeam}`); continue; }
        const perGame = /game \d+ winner/i.test(mkt.question);

        const pred = await fetch(`${API}/predict`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ blue, red, blueTeam, redTeam }),
        }).then((r) => r.json()).catch(() => null);
        if (pred?.withTeam == null) continue;

        const pBlue = pred.withTeam;
        const evals = mkt.outcomes.map((o, i) => ({
          side: o,
          price: mkt.prices[i],
          modelProb: teamsAlike(o, blueTeam) ? pBlue : 1 - pBlue,
        })).map((s) => ({ ...s, edge: s.modelProb - s.price }))
          .sort((a, b) => b.edge - a.edge);
        const best = evals[0];
        if (best.edge < EDGE_MIN || best.price < 0.05 || best.price > 0.95) {
          addLog(`skip ${blueTeam} vs ${redTeam} — best edge ${(best.edge * 100).toFixed(1)}%`);
          continue;
        }
        const stakeU = Math.max(kellyUnits(best.modelProb, best.price), 0.5);
        const res = await placeTrade({
          marketId: mkt.marketId, game: 'lol', title: mkt.question,
          side: best.side, price: best.price, modelProb: best.modelProb,
          stakeU, auto: true, matchId: g.id,
          note: perGame ? 'auto: per-game market'
            : 'auto: series market, game-draft signal',
        });
        if (res?.ok) {
          addLog(`BET ${stakeU.toFixed(1)}u on ${best.side} @ ${cents(best.price)} (model ${(best.modelProb * 100).toFixed(0)}%)`);
          loadTrades();
        }
      }
    } finally {
      scanBusy.current = false;
    }
  }, [markets, addLog, placeTrade, loadTrades]);

  useEffect(() => {
    if (!active || !autoTrade || game !== 'lol') return;
    scanLive();
    const t = window.setInterval(scanLive, 90000);
    return () => window.clearInterval(t);
  }, [active, autoTrade, game, scanLive]);

  const settle = (id: string, result: 'won' | 'lost' | 'void') => {
    fetch(`${API}/paper/settle`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ id, result }),
    }).then(() => loadTrades());
  };

  const manualBet = (m: PolyMarket, i: number) => {
    placeTrade({
      marketId: m.marketId, game, title: m.question, side: m.outcomes[i],
      price: m.prices[i], modelProb: m.prices[i], stakeU: 1, auto: false,
      note: 'manual',
    }).then((r) => {
      if (r?.ok) { addLog(`manual 1u on ${m.outcomes[i]} @ ${cents(m.prices[i])}`); loadTrades(); }
      else addLog(`not placed: ${r?.reason ?? 'error'}`);
    });
  };

  const chip = (label: string, on: boolean, onClick: () => void) => (
    <span
      key={label}
      onClick={onClick}
      style={{
        fontSize: '11px', fontWeight: 700, letterSpacing: '1px', cursor: 'pointer',
        padding: '5px 14px', borderRadius: '2px',
        border: `1px solid ${on ? C.gold : C.border}`,
        color: on ? C.bgDeep : C.textMid,
        backgroundColor: on ? C.gold : C.bgSlot,
        transition: 'all 0.15s', whiteSpace: 'nowrap',
      }}
    >
      {label}
    </span>
  );

  const matchMarkets = markets.filter((m) => m.isMatch);
  const otherMarkets = markets.filter((m) => !m.isMatch);

  const pnlOf = (t: Trade) =>
    t.status === 'won' ? t.stakeU * 100 * (1 / t.price - 1)
      : t.status === 'lost' ? -t.stakeU * 100 : 0;

  const statusColor = (s: Trade['status']) =>
    s === 'won' ? C.blueBright : s === 'lost' ? C.redBright : s === 'void' ? C.textDim : C.gold;

  const marketRow = (m: PolyMarket) => (
    <div key={m.marketId} style={{ backgroundColor: C.bgPanel, border: `1px solid ${C.border}`, borderRadius: '3px', padding: '10px 14px', display: 'flex', flexDirection: 'column', gap: '8px' }}>
      <div style={{ fontSize: '12px', color: C.goldBright, fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }} title={m.eventTitle}>
        {m.question}
      </div>
      <div style={{ display: 'flex', gap: '8px' }}>
        {m.outcomes.slice(0, 2).map((o, i) => (
          <div
            key={o}
            onClick={() => manualBet(m, i)}
            className="team-option"
            title={`Paper-bet 1u ($100) on ${o} at ${cents(m.prices[i])}`}
            style={{
              flex: 1, display: 'flex', justifyContent: 'space-between', alignItems: 'center',
              padding: '7px 10px', backgroundColor: C.bgSlot, borderRadius: '2px', cursor: 'pointer',
              border: `1px solid ${i === 0 ? C.blueDeep : C.redDeep}`,
            }}
          >
            <span style={{ fontSize: '11px', color: C.textMid, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis', marginRight: '8px' }}>{o}</span>
            <span style={{ fontSize: '13px', fontWeight: 700, color: i === 0 ? C.blueBright : C.redBright }}>{cents(m.prices[i])}</span>
          </div>
        ))}
      </div>
    </div>
  );

  return (
    <div className="no-scrollbar" style={{ flex: 1, overflowY: 'auto', padding: '18px 32px', display: 'flex', flexDirection: 'column', gap: '16px' }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
        {chip('LEAGUE', game === 'lol', () => setGame('lol'))}
        {chip('DOTA 2', game === 'dota', () => setGame('dota'))}
        <span style={{ width: '1px', height: '20px', backgroundColor: C.border }} />
        {chip(autoTrade ? 'AUTO-TRADE ON' : 'AUTO-TRADE OFF', autoTrade, () => setAutoTrade(!autoTrade))}
        {chip('⟳ REFRESH', false, () => { loadMarkets(game); loadTrades(); })}
        <div style={{ flex: 1 }} />
        {summary && (
          <div style={{ display: 'flex', gap: '18px', fontSize: '11px', letterSpacing: '1px', color: C.textMid, alignItems: 'center' }}>
            <span>RECORD <span style={{ color: C.goldBright, fontWeight: 700 }}>{summary.wins}-{summary.losses}{summary.open ? ` (${summary.open} open)` : ''}</span></span>
            <span>STAKED <span style={{ color: C.goldBright, fontWeight: 700 }}>{usd(summary.stakedUsd)}</span></span>
            <span>P&L <span style={{ color: summary.pnlUsd >= 0 ? C.blueBright : C.redBright, fontWeight: 700 }}>{usd(summary.pnlUsd)}</span></span>
            <span>ROI <span style={{ color: summary.roi >= 0 ? C.blueBright : C.redBright, fontWeight: 700 }}>{(summary.roi * 100).toFixed(1)}%</span></span>
          </div>
        )}
      </div>

      <div style={{ fontSize: '10px', color: C.textDim, letterSpacing: '0.5px' }}>
        Paper trading only — 1u = $100. Auto-trade watches live LoL games: when a full draft is in and the model's edge vs the Polymarket price is ≥ {EDGE_MIN * 100}%, it wagers half-Kelly (match markets are usually whole-series; the model prices the current game — treat results accordingly). Click any outcome to paper-bet 1u manually. Keep this page open for auto-trading.
      </div>

      <div style={{ display: 'flex', gap: '24px', alignItems: 'flex-start' }}>
        {/* markets */}
        <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', gap: '10px' }}>
          <div style={{ fontSize: '11px', letterSpacing: '3px', color: C.gold, fontWeight: 700, borderBottom: `1px solid ${C.border}`, paddingBottom: '6px' }}>
            MATCH MARKETS {mLoading ? '· LOADING…' : `(${matchMarkets.length})`}
          </div>
          {mError && <div style={{ color: C.redBright, fontSize: '12px' }}>{mError}</div>}
          {matchMarkets.map(marketRow)}
          {otherMarkets.length > 0 && (
            <>
              <div style={{ fontSize: '11px', letterSpacing: '3px', color: C.textDim, fontWeight: 700, borderBottom: `1px solid ${C.border}`, paddingBottom: '6px', marginTop: '8px' }}>
                OTHER MARKETS ({otherMarkets.length})
              </div>
              {otherMarkets.slice(0, 20).map(marketRow)}
            </>
          )}
        </div>

        {/* ledger + log */}
        <div style={{ width: '520px', flexShrink: 0, display: 'flex', flexDirection: 'column', gap: '10px' }}>
          <div style={{ fontSize: '11px', letterSpacing: '3px', color: C.gold, fontWeight: 700, borderBottom: `1px solid ${C.border}`, paddingBottom: '6px' }}>
            PAPER LEDGER
          </div>
          {trades.length === 0 && (
            <div style={{ color: C.textDim, fontSize: '12px' }}>No paper trades yet.</div>
          )}
          {trades.map((t) => (
            <div key={t.id} style={{ backgroundColor: C.bgPanel, border: `1px solid ${C.border}`, borderLeft: `3px solid ${statusColor(t.status)}`, borderRadius: '3px', padding: '8px 12px', display: 'flex', flexDirection: 'column', gap: '4px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', gap: '10px' }}>
                <span style={{ fontSize: '11px', color: C.goldBright, fontWeight: 600, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }} title={t.title}>{t.title}</span>
                <span style={{ fontSize: '10px', fontWeight: 700, letterSpacing: '1px', color: statusColor(t.status), flexShrink: 0 }}>
                  {t.status.toUpperCase()}{t.status !== 'open' && t.status !== 'void' ? ` ${usd(pnlOf(t))}` : ''}
                </span>
              </div>
              <div style={{ fontSize: '10px', color: C.textMid, display: 'flex', gap: '12px', flexWrap: 'wrap', alignItems: 'center' }}>
                <span>{t.ts}</span>
                <span style={{ color: C.goldBright, fontWeight: 700 }}>{t.side}</span>
                <span>@{cents(t.price)}</span>
                <span>model {(t.modelProb * 100).toFixed(0)}%</span>
                <span>edge {(t.edge * 100).toFixed(1)}%</span>
                <span style={{ color: C.gold, fontWeight: 700 }}>{t.stakeU.toFixed(1)}u</span>
                {t.auto && <span style={{ color: C.textDim }}>AUTO</span>}
                {t.status === 'open' && (
                  <span style={{ display: 'flex', gap: '6px', marginLeft: 'auto' }}>
                    <span onClick={() => settle(t.id, 'won')} style={{ cursor: 'pointer', color: C.blueBright, fontWeight: 700 }}>WON</span>
                    <span onClick={() => settle(t.id, 'lost')} style={{ cursor: 'pointer', color: C.redBright, fontWeight: 700 }}>LOST</span>
                    <span onClick={() => settle(t.id, 'void')} style={{ cursor: 'pointer', color: C.textDim, fontWeight: 700 }}>VOID</span>
                  </span>
                )}
              </div>
            </div>
          ))}

          <div style={{ fontSize: '11px', letterSpacing: '3px', color: C.textDim, fontWeight: 700, borderBottom: `1px solid ${C.border}`, paddingBottom: '6px', marginTop: '8px' }}>
            ACTIVITY
          </div>
          <div style={{ fontSize: '10px', color: C.textDim, display: 'flex', flexDirection: 'column', gap: '3px' }}>
            {log.length === 0 && <span>Nothing yet — auto-trade scans every 90s while this page is open.</span>}
            {log.map((l, i) => <span key={i}>{l}</span>)}
          </div>
        </div>
      </div>
    </div>
  );
}
