"""A simulated DraftKings contest: the field, tournament candidates, and what each lineup earns.

  scenarios    the field locks knowing who is playing; we may be running hours earlier. So the
               sims are split by whether the biggest in-doubt players suit up, and each case
               gets its own field (in the sims where a star sits, the field is on his backup).
  field        thousands of opponents, each the best lineup for his own noisy copy of the
               public projections: a sharp tier close to ours, a casual tier leaning on
               DraftKings' season averages. Their picks give every player's ownership, and
               the scores to beat in each sim.
  candidates   our pool: best lineups for the projections, for single sims of the slate blended
               with the projections (lineups whose players go off together), for projections
               marked down by ownership (leverage), and for the floor (cash games).
  evaluate     every candidate against the field in every sim: where it would finish, so its
               cash rate, top-1% rate and tournament return under a top-heavy payout.
  portfolio    the set of lineups to enter: greedy on return, rewarding lineups that win in
               sims where the ones already chosen do not.
"""
import numpy as np

from . import optimize as O

# the field: (share of entries, projection error per player (lognormal sd), weight on DraftKings' season average)
# - a sharp third on projections like ours, the rest noisier and leaning on the average shown on the draft page
FIELD_MIX = [(0.35, 0.07, 0.10), (0.65, 0.17, 0.35)]
NEG = -1000.0            # value of a player a lineup may not use
CASH_LINE = 0.45         # share of a 50/50 or double-up field that gets paid
RHO = 0.5                # portfolio: credit for money won in sims where another of our lineups already won more
PAID, RAKE, MIN_CASH = 0.22, 0.15, 1.6


def gpp_payouts(entrants, first=0.15):
    """Prize (in entry fees) for each finishing place of a top-heavy tournament: the top PAID
    share cash, at least MIN_CASH each, the rest of the pool by place ** -alpha with alpha set
    so that first place takes `first` of the prize pool."""
    n_paid = max(1, int(round(entrants * PAID)))
    pool = (1 - RAKE) * entrants
    rest = max(pool - MIN_CASH * n_paid, 0.0)
    place = np.arange(1, n_paid + 1, dtype=float)
    want = min(max((first * pool - MIN_CASH) / max(rest, 1e-9), 1.0 / n_paid), 0.95)
    lo, hi = 0.0, 6.0
    for _ in range(60):
        a = (lo + hi) / 2
        if 1.0 / (place ** -a).sum() < want:
            lo = a
        else:
            hi = a
    power = place ** -hi
    pay = np.zeros(entrants)
    pay[:n_paid] = MIN_CASH + rest * power / power.sum()
    return pay


def payout_table(n_field, entrants, first):
    """T[b] = expected prize when b of the n_field sampled opponents beat us: the sample stands
    for `entrants` opponents, so b maps to a block of finishing places."""
    pay = gpp_payouts(entrants, first)
    T = np.zeros(n_field + 1)
    for b in range(n_field + 1):
        lo = int(b * entrants / n_field)
        hi = max(lo + 1, int((b + 1) * entrants / n_field))
        T[b] = pay[lo:hi].mean() if lo < entrants else 0.0
    return T


def indicator(lineups, n):
    A = np.zeros((len(lineups), n), dtype=np.float32)
    A[np.repeat(np.arange(len(lineups)), lineups.shape[1]), lineups.ravel()] = 1.0
    return A


def scenarios(act, p_tag, impact, k=2, min_share=0.04):
    """Sims grouped by which of the k most important in-doubt players play.
    Returns (those players, [(code, sim indices)]); bit b of code = player b plays.
    Cases too rare to field on their own join the most common one."""
    doubt = [int(j) for j in np.argsort(-impact) if 0.05 < p_tag[j] < 0.95 and impact[j] > 0][:k]
    code = np.zeros(len(act), dtype=int)
    for b, j in enumerate(doubt):
        code += act[:, j].astype(int) << b
    groups = {int(c): np.nonzero(code == c)[0] for c in np.unique(code)}
    big = max(groups, key=lambda c: len(groups[c]))
    out = {}
    for c, idx in groups.items():
        out.setdefault(c if len(idx) >= max(min_share * len(act), 150) else big, []).append(idx)
    return doubt, [(c, np.sort(np.concatenate(v))) for c, v in sorted(out.items(), key=lambda t: -sum(len(i) for i in t[1]))]


def field_values(mean, avg, n, rng):
    """Player values for n opponents [n, players]: each tier of FIELD_MIX blends the sims' mean
    with the season average its way and adds its own errors. Players under half a point are out."""
    out = []
    for i, (share, sd, w) in enumerate(FIELD_MIX):
        k = n - sum(len(o) for o in out) if i == len(FIELD_MIX) - 1 else int(round(share * n))
        public = np.where(mean > 0.5, (1 - w) * mean + w * avg, NEG)
        out.append(public[None, :] * rng.lognormal(0.0, sd, size=(k, len(mean))))
    return np.vstack(out)


def candidate_values(mean, floor, X, own, n, rng):
    """Player values for our candidate lineups [n, players]."""
    n1, n2, n4 = n // 5, n // 2, n // 12
    n3 = n - n1 - n2 - n4
    C1 = mean[None, :] * rng.lognormal(0.0, 0.08, size=(n1, len(mean)))
    k = rng.integers(0, len(X), size=n2 + n3)
    lam = rng.uniform(0.25, 1.0, size=(n2 + n3, 1))                      # 1 = the best lineup of that one sim
    C2 = mean[None, :] + lam * (X[k] - mean[None, :])
    theta = rng.uniform(0.15, 0.6, size=(n3, 1))
    C2[n2:] *= 1.0 - theta * own[None, :]
    w = rng.uniform(0.3, 0.7, size=(n4, 1))
    C4 = (w * mean[None, :] + (1 - w) * floor[None, :]) * rng.lognormal(0.0, 0.04, size=(n4, len(mean)))
    return np.vstack([C1, C2, C4])


def team_ok(lineups, team, max_team):
    """Rows with no more than max_team players from one team."""
    t = np.sort(np.asarray(team)[lineups], axis=1)
    run = np.ones(len(t), dtype=int)
    best = np.ones(len(t), dtype=int)
    for c in range(1, t.shape[1]):
        run = np.where(t[:, c] == t[:, c - 1], run + 1, 1)
        best = np.maximum(best, run)
    return best <= max_team


def evaluate(X, cand, fld, chunk=500):
    """B[sims, candidates] = how many of the sampled field beat the candidate in that sim, and
    S[sims, candidates] its score."""
    n = X.shape[1]
    A, F = indicator(cand, n), indicator(fld, n)
    B = np.zeros((len(X), len(cand)), dtype=np.int32)
    S = np.zeros((len(X), len(cand)), dtype=np.float32)
    nf = len(fld)
    for s in range(0, len(X), chunk):
        x = X[s:s + chunk]
        fs = np.sort(x @ F.T, axis=1)
        cs = x @ A.T
        S[s:s + chunk] = cs
        for k in range(len(x)):
            B[s + k] = nf - np.searchsorted(fs[k], cs[k], side="right")
    return B, S


def dupes(cand, fld, entrants):
    """Expected number of opponents on exactly this lineup (they split the prize)."""
    key = lambda lu: tuple(sorted(int(p) for p in lu))
    count = {}
    for lu in fld:
        k = key(lu)
        count[k] = count.get(k, 0) + 1
    return np.array([count.get(key(lu), 0) for lu in cand], dtype=float) * entrants / max(len(fld), 1)


def metrics(B, S, n_field, entrants, dup, first):
    T = payout_table(n_field, entrants, first)
    share = 1.0 / (1.0 + dup)
    pay = np.zeros(B.shape[1])
    for s in range(0, len(B), 1000):
        pay += T[B[s:s + 1000]].sum(axis=0)
    q = np.zeros((3, S.shape[1]))
    rate = {k: np.zeros(S.shape[1]) for k in ("cash", "top10", "top1", "win")}
    for c in range(0, S.shape[1], 400):                                  # S is float16, B uint16: work in slices
        q[:, c:c + 400] = np.percentile(S[:, c:c + 400].astype(np.float32), [10, 25, 90], axis=0)
        b = B[:, c:c + 400]
        rate["cash"][c:c + 400] = (b < CASH_LINE * n_field).mean(axis=0)
        rate["top10"][c:c + 400] = (b < 0.10 * n_field).mean(axis=0)
        rate["top1"][c:c + 400] = (b < 0.01 * n_field).mean(axis=0)
        rate["win"][c:c + 400] = (b == 0).mean(axis=0)
    return {"ev": pay / len(B) * share, "mean": S.mean(axis=0, dtype=np.float64), "sd": S.std(axis=0, dtype=np.float64),
            "p10": q[0], "p25": q[1], "p90": q[2], "cash": rate["cash"], "top10": rate["top10"], "top1": rate["top1"],
            "win": rate["win"] * share, "dup": dup, "T": T}


def portfolio(B, T, share, cand, k, short=500, max_shared=6, max_exposure=0.7):
    """Indices of k candidates: greedy on (1 - RHO) * E[best prize among ours] + RHO * E[all our prizes],
    no two sharing more than max_shared players, no player in more than max_exposure of them."""
    ev = np.zeros(B.shape[1])
    for s in range(0, len(B), 1000):
        ev += T[B[s:s + 1000]].sum(axis=0)
    ev = ev / len(B) * share
    top = np.argsort(-ev)[:short]
    PM = (T[B[:, top]] * share[top][None, :]).astype(np.float32)
    best = np.zeros(len(B), dtype=np.float32)
    sets = [set(int(p) for p in cand[j]) for j in top]
    chosen, used = [], {}
    cap = max(1, int(np.ceil(max_exposure * k))) if k >= 4 else k
    for _ in range(k):
        gain = (1 - RHO) * (np.maximum(PM, best[:, None]) - best[:, None]).mean(axis=0) + RHO * PM.mean(axis=0)
        for i in range(len(top)):
            if i in chosen or any(len(sets[i] & sets[c]) > max_shared for c in chosen) \
                    or any(used.get(p, 0) >= cap for p in sets[i]):
                gain[i] = -1.0
        i = int(gain.argmax())
        if gain[i] < 0:
            break
        chosen.append(i)
        best = np.maximum(best, PM[:, i])
        for p in sets[i]:
            used[p] = used.get(p, 0) + 1
    return [int(top[i]) for i in chosen]
