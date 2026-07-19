

// Local dev talks to serve.py directly; deployed builds hit the same-origin
// /api functions (override either with VITE_API_URL).
export const API = import.meta.env.VITE_API_URL
  || (import.meta.env.DEV ? 'http://localhost:8000' : '/api');
export const PLACEHOLDER = '/assets/roles/ChampionSquare.png';
export const GOLD_ICON = 'https://ddragon.leagueoflegends.com/cdn/5.5.1/img/ui/gold.png';
export const ROLE_LABELS = ['TOP', 'JNG', 'MID', 'BOT', 'SUP'];
export const ROLE_KEYS = ['top', 'jng', 'mid', 'bot', 'sup'];

export interface Champion {
  id: string;
  name: string;
  image: { full: string };
  tags: string[];
}

export interface SlotInfo {
  player?: string | null;
  playerWr?: number;
  playerGames?: number;
  muWr?: number;
  muGd15?: number | null;
  muGames?: number;
}


export const C = {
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


const ALIASES: Record<string, string> = {
  nunuwillump: 'nunu',
  wukong: 'monkeyking',
  renataglasc: 'renata',
};

export function normChamp(name: string): string {
  const key = (name || '').toLowerCase().replace(/[^a-z]/g, '');
  return ALIASES[key] ?? key;
}

/* ---- Polymarket helpers (used by Draft, Live and Poly pages) ---- */

export interface PolyMarket {
  marketId: string;
  eventTitle: string;
  question: string;
  outcomes: string[];
  prices: number[];
  isMatch: boolean;
  gameStartTime?: string | null;
  endDate?: string | null;
  volume?: number | null;
}

export const tkey = (s: string) => (s || '').toLowerCase().replace(/[^a-z0-9]/g, '');

export const teamsAlike = (a: string, b: string) => {
  const x = tkey(a); const y = tkey(b);
  return x.length >= 3 && y.length >= 3 && (x.includes(y) || y.includes(x));
};

/** Best head-to-head market for a matchup: exact "Game N Winner" if gameN is
 *  known, else the lowest-numbered open per-game market, else the series. */
export function findH2HMarket(
  markets: PolyMarket[], a: string, b: string, gameN?: number | null,
): PolyMarket | null {
  const cands = markets.filter((m) => m.isMatch
    && !/handicap/i.test(m.question)
    && m.outcomes.some((o) => teamsAlike(o, a))
    && m.outcomes.some((o) => teamsAlike(o, b)));
  if (cands.length === 0) return null;
  if (gameN != null) {
    const exact = cands.find((m) => new RegExp(`game ${gameN} winner`, 'i').test(m.question));
    if (exact) return exact;
  }
  const perGame = cands
    .map((m) => ({ m, n: Number((/game (\d+) winner/i.exec(m.question) || [])[1] ?? NaN) }))
    .filter((x) => Number.isFinite(x.n))
    .sort((x, y) => x.n - y.n);
  if (perGame.length) return perGame[0].m;
  return cands.find((m) => !/game \d+ winner/i.test(m.question)) ?? cands[0];
}

export function marketTag(m: PolyMarket): string {
  const g = /game (\d+) winner/i.exec(m.question);
  if (g) return `GAME ${g[1]}`;
  const bo = /\((BO\d)\)/i.exec(m.question);
  return bo ? `SERIES ${bo[1].toUpperCase()}` : 'SERIES';
}

/** Half-Kelly stake for buying a binary outcome at `price` believing `p`.
 *  Returns EV per $1 (`edge`) and units (1u = 1% bankroll, capped). */
export function kellyFromPrice(p: number, price: number, cap = 5) {
  const edge = price > 0 ? p / price - 1 : 0;
  const f = price < 1 ? (p - price) / (1 - price) : 0;
  return { edge, units: Math.min((Math.max(f, 0) * 100) / 2, cap) };
}

export const GLOBAL_CSS = `
  .no-scrollbar { scrollbar-width: none; -ms-overflow-style: none; }
  .no-scrollbar::-webkit-scrollbar { display: none; width: 0; height: 0; }
  .champ-card:hover .champ-img { transform: scale(1.08); }
  .team-option:hover { background-color: #1e232866 !important; color: #f0e6d2 !important; }
  .live-row:hover { border-color: #c8aa6e88 !important; }
  @keyframes nextpulse {
    0%, 100% { box-shadow: 0 0 5px #c8aa6e44, inset 0 0 6px #c8aa6e22; }
    50% { box-shadow: 0 0 16px #c8aa6ebb, inset 0 0 10px #c8aa6e33; }
  }
  @keyframes livepulse {
    0%, 100% { opacity: 1; }
    50% { opacity: 0.35; }
  }
`;
