// Suggests a parlay per game: pick the legs the model likes most, then trade
// probability for price until the parlay clears a target payout.
import { calcRow } from "./board";
import { decimalOdds } from "./format";

const PRIOR_GAMES = 10;   // pseudo-games pulling a thin sample back toward 50%
const MAX_LEGS = 6;
// Legs cheaper than this barely move the payout and just pad the slip.
const MIN_LEG_DEC = 1.1;
// Scoring/rebounding/assist markets only. Steals, blocks, turnovers and the
// double/triple-double markets are low-count and swingy, so they are left out
// of suggestions even though the board still lists them.
// (The markets themselves come from the sport profile: D.sp.parlayCats.)

/** Blend of the hit rates we actually have, shrunk toward 50% by sample size.
 *  This is the Score column's hit-rate half on its own - Score also folds in
 *  matchup and projection, which makes it a ranking, not a probability. */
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

/** Legs worth considering for one player: those not beaten on BOTH probability
 *  and price by another of their own lines. Keeps the cheap-and-likely ones and
 *  the long-shot alt lines, drops everything strictly worse. */
function paretoFront(legs) {
  const by = [...legs].sort((a, b) => b.p - a.p || b.dec - a.dec);
  const out = [];
  let bestDec = 0;
  for (const l of by) {
    if (l.dec > bestDec) { out.push(l); bestDec = l.dec; }
  }
  return out;
}

/** Every priced line in a game, both sides, as candidate legs grouped by player.
 *  `minDec` drops near-certain filler; `maxDec` keeps any single leg from being
 *  longer than the whole parlay is meant to pay. */
export function candidates(D, gameId, { minDec = MIN_LEG_DEC, maxDec = Infinity } = {}) {
  const PARLAY_CATS = new Set(D.sp.parlayCats);
  const byPlayer = new Map();
  for (const r of D.bookRows) {
    if (r.game !== gameId || !r.books.length || !PARLAY_CATS.has(r.cat)) continue;
    // Overs only - alt lines mostly, which is where the price lives.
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

/** Build one game's parlay: seed with the model's most-liked legs, then take the
 *  move that buys the most price for the least probability - swapping a line or
 *  adding a player, whichever is better - until the target payout is reached. */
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

    // A move that already clears the target beats one that only makes progress,
    // and among those we take the likeliest - which is also the one that
    // overshoots least, since paying for odds you were not asked for costs
    // probability. Without this split the raw odds-per-probability ratio will
    // happily jump a 2.96 parlay to 24.44 to clear a target of 5.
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

    // swap one leg for another line - same player, or a player not yet in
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
    // or add another player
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
