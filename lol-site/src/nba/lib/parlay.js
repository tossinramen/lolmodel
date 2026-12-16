import { calcRow } from "./board";
import { decimalOdds } from "./format";

const PRIOR_GAMES = 10;
const MAX_LEGS = 6;
const MIN_LEG_DEC = 1.1;

export function modelProb(c) {
  const parts = [[c.sLast, 0.10, 10], [c.sCur, 0.15, 10], [c.h2h, 0.10, 3],
                 [c.l5, 0.20, 5], [c.l10, 0.20, 10], [c.l20, 0.15, 20]];
  let s = 0, w = 0, n = 0;
  for (const [a, wt, full] of parts) {
    if (!a || !a.n) continue;
    const ww = wt * Math.min(1, a.n / full);
    s += a.p * ww; w += ww; n = Math.max(n, a.n);
  }
  if (!w) return null;
  const raw = s / w;
  return (raw * n + 0.5 * PRIOR_GAMES) / (n + PRIOR_GAMES);
}

function paretoFront(legs) {
  const by = [...legs].sort((a, b) => b.p - a.p || b.dec - a.dec);
  const out = [];
  let bestDec = 0;
  for (const l of by) {
    if (l.dec > bestDec) { out.push(l); bestDec = l.dec; }
  }
  return out;
}

export function candidates(D, gameId, { minDec = MIN_LEG_DEC, maxDec = Infinity } = {}) {
  const PARLAY_CATS = new Set(D.sp.parlayCats);
  const byPlayer = new Map();
  for (const r of D.bookRows) {
    if (r.game !== gameId || !r.books.length || !PARLAY_CATS.has(r.cat)) continue;
    for (const side of ["over"]) {
      const row = calcRow(D, r, side);
      const dec = decimalOdds(row.c.best?.o);
      const p = modelProb(row.c);
      if (dec == null || p == null || dec < minDec || dec > maxDec) continue;
      const leg = { pid: r.pid, cat: r.cat, line: row.c.L, side, dec, p,
                    book: row.c.best.b, american: row.c.best.o, main: r.main,
                    game: gameId, opp: r.opp, key: `${r.key}|${side}` };
      if (!byPlayer.has(r.pid)) byPlayer.set(r.pid, []);
      byPlayer.get(r.pid).push(leg);
    }
  }
  const out = [];
  for (const [pid, legs] of byPlayer) out.push({ pid, legs: paretoFront(legs) });
  return out;
}

const odds = legs => legs.reduce((a, l) => a * l.dec, 1);
const prob = legs => legs.reduce((a, l) => a * l.p, 1);

export function buildParlay(D, gameId, { target = 2, minLegs = 3, maxLegs = MAX_LEGS,
                                         exclude = [] } = {}) {
  const banned = new Set(exclude);
  const players = candidates(D, gameId, { minDec: MIN_LEG_DEC, maxDec: target })
    .filter(pl => !banned.has(pl.pid));
  if (players.length < minLegs) return null;

  const best = players
    .map(pl => ({ pid: pl.pid, legs: pl.legs, top: pl.legs.reduce((a, b) => (b.p > a.p ? b : a)) }))
    .sort((a, b) => b.top.p - a.top.p);

  let picked = best.slice(0, minLegs).map(b => b.top);
  const used = () => new Set(picked.map(l => l.pid));

  for (let guard = 0; guard < 40 && odds(picked) < target; guard++) {
    const o0 = odds(picked), p0 = prob(picked);
    let move = null;

    const consider = next => {
      const o1 = odds(next), p1 = prob(next);
      if (o1 <= o0 || p1 <= 0) return;
      const done = o1 >= target;
      const eff = Math.log(o1 / o0) / (Math.log(p0 / p1) || 1e-9);
      const cand = { next, done, p1, eff };
      if (!move) { move = cand; return; }
      if (cand.done !== move.done) { if (cand.done) move = cand; return; }
      if (cand.done ? cand.p1 > move.p1 : cand.eff > move.eff) move = cand;
    };

    for (let i = 0; i < picked.length; i++) {
      const inUse = used();
      for (const pl of players) {
        if (pl.pid !== picked[i].pid && inUse.has(pl.pid)) continue;
        for (const leg of pl.legs) {
          if (leg.key === picked[i].key) continue;
          consider(picked.map((l, j) => (j === i ? leg : l)));
        }
      }
    }
    if (picked.length < maxLegs) {
      const inUse = used();
      for (const pl of players) {
        if (inUse.has(pl.pid)) continue;
        for (const leg of pl.legs) consider([...picked, leg]);
      }
    }
    if (!move) break;
    picked = move.next;
  }

  picked = [...picked].sort((a, b) => b.p - a.p);
  const total = odds(picked), p = prob(picked);
  return { game: gameId, legs: picked, total, prob: p, ev: p * total - 1,
           reachedTarget: total >= target };
}
