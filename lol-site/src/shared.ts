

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
  // true when muWr came from the lolalytics Master+ same-lane table rather
  // than the role-agnostic pro counter table.
  muLane?: boolean;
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

// Bet sizing from the draft-only model's confidence in its pick (backtest Nov 2026, model/IMPROVEMENT_PLAN.md):
// 50-55% 1u, 55-60% 2u, 60-65% 3u, 65-70% 4u, 70%+ 5u.  1u = $1,000 (1% of a $100k bankroll).
export const UNIT_USD = 1000;
export function draftUnits(pBlue: number): { side: 'blue' | 'red'; conf: number; units: number } {
  const side = pBlue >= 0.5 ? 'blue' : 'red';
  const conf = Math.max(pBlue, 1 - pBlue);
  const units = conf >= 0.7 ? 5 : conf >= 0.65 ? 4 : conf >= 0.6 ? 3 : conf >= 0.55 ? 2 : 1;
  return { side, conf, units };
}

const ALIASES: Record<string, string> = {
  nunuwillump: 'nunu',
  wukong: 'monkeyking',
  renataglasc: 'renata',
};

export function normChamp(name: string): string {
  const key = (name || '').toLowerCase().replace(/[^a-z]/g, '');
  return ALIASES[key] ?? key;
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
