"""Exact DraftKings Classic lineup solver.

One 0/1 variable per (player, slot he may fill): each of the eight slots filled once, a
player used at most once, salary under the cap, at most seven from one game (DraftKings
wants two games in a lineup). Solved with HiGHS through scipy; a solve is a few
milliseconds, so thousands of lineups (a simulated field, tournament candidates) are
solved in parallel, each for its own version of the projections.
"""
from concurrent.futures import ProcessPoolExecutor

import numpy as np
from scipy.optimize import Bounds, LinearConstraint, linear_sum_assignment, milp
from scipy.sparse import csr_matrix

from .slate import CAP

N_SLOTS = 8
FLEX = np.array([1.0, 1.0, 1.0, 1.0, 1.0, 2.0, 2.0, 3.0])     # how open a slot is: UTIL > G/F > the five positions


class Solver:
    def __init__(self, ok, salary, game, cap=CAP, min_salary=0, max_game=7):
        """ok: [players x 8] slot eligibility (an all-False row keeps a player out);
        salary, game: per player (game as an integer code)."""
        ok = np.asarray(ok, dtype=bool)
        self.n = n = len(ok)
        self.vp, self.vs = np.nonzero(ok)                       # variable -> player, slot
        nv = len(self.vp)
        v = np.arange(nv)
        games = np.unique(np.asarray(game)[self.vp])
        gi = np.searchsorted(games, np.asarray(game)[self.vp])
        rows = np.r_[self.vs, N_SLOTS + self.vp, np.full(nv, N_SLOTS + n), N_SLOTS + n + 1 + gi]
        cols = np.r_[v, v, v, v]
        vals = np.r_[np.ones(nv), np.ones(nv), np.asarray(salary, dtype=float)[self.vp], np.ones(nv)]
        m = N_SLOTS + n + 1 + len(games)
        self.A = csr_matrix((vals, (rows, cols)), shape=(m, nv))
        self.lb = np.r_[np.ones(N_SLOTS), np.zeros(n), float(min_salary), np.zeros(len(games))]
        self.ub = np.r_[np.ones(N_SLOTS), np.ones(n), float(cap), np.full(len(games), float(max_game))]
        self.integrality = np.ones(nv)
        self.bounds = Bounds(0, 1)

    def solve(self, c, avoid=(), max_shared=7):
        """The lineup with the largest sum of c: eight player indices in slot order, or None.
        avoid: lineups this one may share at most `max_shared` players with."""
        cons = [LinearConstraint(self.A, self.lb, self.ub)]
        if len(avoid):
            B = np.zeros((len(avoid), len(self.vp)))
            for i, lu in enumerate(avoid):
                B[i] = np.isin(self.vp, lu)
            cons.append(LinearConstraint(csr_matrix(B), -np.inf, float(max_shared)))
        res = milp(-np.asarray(c, dtype=float)[self.vp], constraints=cons, integrality=self.integrality,
                   bounds=self.bounds)
        if not res.success or res.x is None:
            return None
        x = res.x > 0.5
        lu = np.full(N_SLOTS, -1, dtype=np.int32)
        lu[self.vs[x]] = self.vp[x]
        return lu if (lu >= 0).all() else None

    def top(self, c, k, max_shared=7):
        """The k best lineups by c, each differing from every earlier one."""
        out = []
        for _ in range(k):
            lu = self.solve(c, out, max_shared)
            if lu is None:
                break
            out.append(lu)
        return out


class Fast:
    """Near-exact solver, ~1 ms a lineup, for the thousands of lineups a simulated field and a
    tournament candidate pool need (HiGHS takes ~0.3 s once the values are noisy).

    Price the cap instead of enforcing it: for a price lam per salary dollar the best lineup
    by (value - lam * salary) is a plain slots-to-players assignment, solved exactly. Bisect
    lam until the lineup fits the cap - that lineup is the true optimum for the salary it
    spends - then spend what is left with single and paired swaps."""
    NEG = -1e9

    def __init__(self, ok, salary, game, cap=CAP, min_salary=0, max_game=7):
        ok = np.asarray(ok, dtype=bool)
        self.pool = np.nonzero(ok.any(axis=1))[0]
        self.okT = ok[self.pool].T.copy()                       # [8, m]
        self.sal = np.asarray(salary, dtype=float)[self.pool]
        self.game = np.asarray(game)[self.pool]
        self.cap, self.max_game = float(cap), max_game
        self.exact = None
        self.spec = (ok, salary, game, cap, min_salary, max_game)

    def _match(self, v):
        _, c = linear_sum_assignment(np.where(self.okT, v[None, :], self.NEG), maximize=True)
        return c

    def _polish(self, lu, c):
        sal, okT = self.sal, self.okT
        lu = lu.copy()
        for _ in range(12):
            left = self.cap - sal[lu].sum()
            free = np.ones(len(sal), dtype=bool)
            free[lu] = False
            # one swap: the best replacement for each seat that the leftover salary allows
            gain = np.where(okT & free[None, :] & (sal[None, :] <= sal[lu][:, None] + left),
                            c[None, :] - c[lu][:, None], self.NEG)
            j = gain.argmax(axis=1)
            g1 = gain[np.arange(N_SLOTS), j]
            s = int(g1.argmax())
            best, move = g1[s], [(s, int(j[s]))]
            # two swaps: seat a gets its best replacement at each price, seat b pays for it
            order = np.argsort(sal, kind="stable")
            for a in range(N_SLOTS):
                ca = okT[a] & free
                if not ca.any():
                    continue
                ia = order[ca[order]]
                top = np.maximum.accumulate(c[ia])                # best value at or under each salary
                arg = np.empty(len(ia), dtype=np.int64)
                k = 0
                for t in range(len(ia)):
                    if c[ia[t]] >= c[ia[k]]:
                        k = t
                    arg[t] = k
                for b in range(a + 1, N_SLOTS):
                    cb = np.nonzero(okT[b] & free)[0]
                    if not len(cb):
                        continue
                    room = sal[lu[a]] + sal[lu[b]] + left - sal[cb]          # what seat a may cost
                    pos = np.searchsorted(sal[ia], room, side="right") - 1
                    okb = pos >= 0
                    if not okb.any():
                        continue
                    pa = ia[arg[np.maximum(pos, 0)]]
                    g = np.where(okb & (pa != cb), c[cb] + top[np.maximum(pos, 0)] - c[lu[a]] - c[lu[b]], self.NEG)
                    t = int(g.argmax())
                    if g[t] > best + 1e-9:
                        best, move = g[t], [(a, int(pa[t])), (b, int(cb[t]))]
            if best <= 1e-9:
                break
            for seat, p in move:
                lu[seat] = p
        return lu

    def solve(self, c_full):
        c = np.asarray(c_full, dtype=float)[self.pool]
        lu = self._match(c)
        if self.sal[lu].sum() > self.cap:
            lo, hi = 0.0, float(np.abs(c / self.sal).max()) + 1e-6
            best, best_val = None, -np.inf
            for _ in range(12):                                   # a price high enough to fit the cap
                lu = self._match(c - hi * self.sal)
                if self.sal[lu].sum() <= self.cap:
                    best, best_val = lu, c[lu].sum()
                    break
                lo, hi = hi, hi * 2
            for _ in range(22):
                lam = (lo + hi) / 2
                lu = self._match(c - lam * self.sal)
                if self.sal[lu].sum() <= self.cap:
                    hi = lam
                    val = c[lu].sum()
                    if val > best_val:
                        best, best_val = lu, val
                else:
                    lo = lam
            if best is None:
                best = self._match(c - hi * self.sal)
                if self.sal[best].sum() > self.cap:
                    return self._exact(c_full)
            lu = self._polish(best, c)
        if np.bincount(self.game[lu]).max() > self.max_game:
            return self._exact(c_full)
        return self.pool[lu].astype(np.int32)

    def _exact(self, c_full):
        if self.exact is None:
            self.exact = Solver(*self.spec)
        return self.exact.solve(c_full)


_S = None


def _init(spec):
    global _S
    _S = Fast(*spec)


def _batch(C):
    out = np.full((len(C), N_SLOTS), -1, dtype=np.int32)
    for i, c in enumerate(C):
        lu = _S.solve(c)
        if lu is not None:
            out[i] = lu
    return out


def solve_many(spec, C, workers):
    """One lineup per row of C (each row a full set of player values; a large negative value
    keeps a player out of that row's lineup). A row with no lineup comes back as -1s."""
    C = np.asarray(C, dtype=np.float64)
    if len(C) == 0:
        return np.zeros((0, N_SLOTS), dtype=np.int32)
    chunks = np.array_split(C, max(1, min(len(C) // 25, workers * 6)))
    if workers <= 1 or len(C) < 50:
        _init(spec)
        out = [_batch(ch) for ch in chunks]
    else:
        with ProcessPoolExecutor(max_workers=workers, initializer=_init, initargs=(spec,)) as ex:
            out = list(ex.map(_batch, chunks))
    return np.vstack(out)


def valid(lineups, C=None):
    """Rows that are real lineups (and, given the values they were solved for, use no barred player)."""
    ok = (lineups >= 0).all(axis=1)
    if C is not None and ok.any():
        ok[ok] &= (np.take_along_axis(np.asarray(C)[ok], lineups[ok], axis=1) > -100).all(axis=1)
    return lineups[ok]


def unique(lineups):
    """Distinct lineups (as player sets) and how many times each came up."""
    if len(lineups) == 0:
        return lineups, np.zeros(0, dtype=int)
    key = np.sort(lineups, axis=1)
    _, first, count = np.unique(key, axis=0, return_index=True, return_counts=True)
    order = np.argsort(first)
    return lineups[first[order]], count[order]


def flex_order(lu, ok, tip_rank):
    """The same eight players re-seated so the latest tip-offs sit in the most open slots
    (UTIL, then G/F): a late scratch can then be swapped for anyone still to play."""
    cost = np.full((N_SLOTS, N_SLOTS), 1e6)
    for i, p in enumerate(lu):
        cost[i, ok[p]] = -FLEX[ok[p]] * tip_rank[p]
    r, c = linear_sum_assignment(cost)
    if cost[r, c].max() >= 1e6:
        return lu
    out = np.empty(N_SLOTS, dtype=np.int32)
    out[c] = np.asarray(lu)[r]
    return out
