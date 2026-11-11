"""Tonight's DraftKings points for every player on the slate, sim by sim.

The game sims (nbasim) play each game possession by possession: who dresses, minutes,
usage shifting to whoever is on the floor, pace, blowouts, overtime - anchored to the
market spread and total. Every sim is a full box score, so a player's DraftKings score
(double-double and triple-double bonuses included) comes out per sim, and team-mates
and opponents move together the way they do in a real game.

The sims' rates come from past games; the prop market knows tonight (a role change, a
minutes limit, who guards whom). So each stat is scaled until the sims agree with the
books' lines - most of the way, see MKT_W - before the points are added up.
"""
import json
from pathlib import Path

import numpy as np
import pandas as pd

from nbasim import data, engine as E, params as PR, sim
from nbasim import run as R

STATS = ["pts", "reb", "ast", "stl", "blk", "tov", "fg3m"]           # the first five can make a double-double
COL = [E.PTS, E.REB, E.AST, E.STL, E.BLK, E.TOV, E.FG3M]
PTS_W = np.array([1.0, 1.25, 1.5, 2.0, 2.0, -0.5, 0.5], dtype=np.float32)
COMBOS = {"pra": ("pts", "reb", "ast"), "pr": ("pts", "reb"), "pa": ("pts", "ast"), "ra": ("reb", "ast")}

# fitted by `python -m nbadfs.backtest` on a full season of sims against real box scores
_C = json.loads(Path(__file__).with_name("calib.json").read_text()) if Path(__file__).with_name("calib.json").exists() else {}
MIN_PREV_W = 0.07        # minutes: weight of last season's games once this one has started (params.PREV_SEASON_W)
BENCH = (_C.get("min_knots", [0, 48]), _C.get("bench", [1.0, 1.0]))    # scale on a projection, by sim minutes
ROLE_SD = _C.get("role_sd", 0.0)         # extra game-to-game swing in a player's whole line (the sims' ranges need none)
_W = _C.get("mkt_w", 0.8)
MKT_W = {"pts": _W, "reb": _W, "ast": _W, "fg3m": 0.9 * _W, "stl": 0.6 * _W, "blk": 0.6 * _W}   # share of the way to the market
MKT_SHADE = _C.get("mkt_shade", 1.0)     # the books shade lines toward the over: the market's scale is marked down by this
REST_W = _C.get("rest_w", 0.0)           # stats with no line of their own follow the player's other lines this far
# a player the books leave unpriced in a game they have priced is not expected to do much: scale by his projection
NOLINE = (_C.get("noline_proj", [0, 100]), _C.get("noline_scale", [1.0, 1.0]))
PRICED_GAME = 8          # players with lines before a game counts as priced
# The game's line. The sims are tuned to each team's implied score, but through shooting alone
# (a high total is partly more possessions: more of everything), and their fourth-quarter
# benching takes less from the starters of a lopsided game than really goes. Measured on two
# seasons: lowest-total games +1.9% too high, highest -2.4%; big roles on a 12+ point underdog
# +5.8% too high, on a 12+ favourite +1.9%, the bench in those games ~10% too low.
TOTAL_K = _C.get("total_k", 0.0)         # per point of total above the league's average total
DOG_K = _C.get("dog_k", 0.0)             # big roles on the underdog, at a spread of LOPSIDED[1]
FAV_K = _C.get("fav_k", 0.0)             # ... on the favourite
BENCH_K = _C.get("bench_k", 0.0)         # small roles, either side
LOPSIDED = (6.0, 16.0)   # spread where a game starts to count as lopsided, and where the scales above apply in full


def game_scale(dev, fav, minutes):
    """Scale on a projection for his game's line. dev: the total minus the league's average
    total; fav: points his team is favoured by (negative = underdog); minutes: his sim minutes."""
    ramp = np.clip((np.abs(fav) - LOPSIDED[0]) / (LOPSIDED[1] - LOPSIDED[0]), 0.0, 1.5)
    big = np.clip((np.asarray(minutes, dtype=float) - 24.0) / 6.0, 0.0, 1.0)        # 0 at 24 minutes, 1 from 30
    bench = np.clip((18.0 - np.asarray(minutes, dtype=float)) / 6.0, 0.0, 1.0)      # 1 to 12 minutes, 0 from 18
    return (1.0 + TOTAL_K * dev) * (1.0 - np.where(np.asarray(fav) < 0, DOG_K, FAV_K) * ramp * big + BENCH_K * ramp * bench)


def average_total(L, day):
    """The league's average closing total over the year before `day` (what 'a high total' is measured against)."""
    x = L[(L.date < day) & (L.date >= (pd.Timestamp(day) - pd.Timedelta(days=365)).strftime("%Y-%m-%d")) & L.total.notna()]
    return float(x.total.mean()) if len(x) >= 100 else 228.0
F_RANGE = (0.5, 2.0)     # a stat is never scaled further than this
P_LINE = (0.12, 0.88)    # lines priced outside this say little about the middle of the distribution
ONE_SIDED = 0.14         # logit margin taken off a price quoted on the over only (-115 both ways = 0.14)


def dk_points(S):
    """S[..., 7] in STATS order -> DraftKings points."""
    tens = (S[..., :5] >= 10).sum(axis=-1)
    return S @ PTS_W + 1.5 * (tens >= 2) + 3.0 * (tens >= 3)


# ------------------------------------------------------------------ the prop market
def _p(o):
    return 100.0 / (o + 100.0) if o > 0 else -o / (-o + 100.0)


def _logit(p):
    p = np.clip(p, 0.005, 0.995)
    return np.log(p / (1 - p))


def market_lines(props, games):
    """{pid: {cat: [(line, chance over, weight)]}} from every book's prices on the slate's games."""
    out = {}
    for pr in props:
        if pr.get("game") not in games:
            continue
        ls, ws = [], []
        for b in pr.get("books", []):
            o, u = b.get("o"), b.get("u")
            if o is None:
                continue
            if u is not None:
                po, pu = _p(o), _p(u)
                ls.append(_logit(po / (po + pu)))
                ws.append(2.0)
            else:
                ls.append(_logit(_p(o)) - ONE_SIDED)
                ws.append(1.0)
        if not ls:
            continue
        p = 1 / (1 + np.exp(-np.average(ls, weights=ws)))
        if P_LINE[0] <= p <= P_LINE[1]:
            out.setdefault(int(pr["pid"]), {}).setdefault(pr["cat"], []).append((float(pr["line"]), float(p), float(sum(ws))))
    return out


def fit_factor(x, lines):
    """The scale f that makes f * x (the sims' values, games he plays) agree with the market's
    chances over each line. Counts are smoothed between whole numbers so f moves continuously."""
    x = np.asarray(x, dtype=np.int64)
    if len(x) == 0 or x.max() <= 0:
        return 1.0
    surv = 1.0 - np.cumsum(np.bincount(x)) / len(x)                    # surv[k] = P(x > k), at k + 0.5
    t = np.r_[-0.5, np.arange(len(surv)) + 0.5]
    s = np.r_[1.0, surv]
    L = np.array([a for a, _, _ in lines])
    p = np.array([b for _, b, _ in lines])
    w = np.array([c for _, _, c in lines])
    fs = np.exp(np.linspace(np.log(F_RANGE[0]), np.log(F_RANGE[1]), 141))
    q = np.interp(L[None, :] / fs[:, None], t, s)
    loss = (((_logit(q) - _logit(p)) ** 2) * w).sum(axis=1) + 1e-6 * np.log(fs) ** 2
    if loss.max() - loss.min() < 1e-9:
        return 1.0
    return float(fs[int(np.argmin(loss))])


def market_raw(own, lines):
    """{stat: the scale that makes the sims agree with the books on that stat}. own: {stat: int
    array over the sims he plays}; lines: {cat: [(line, p, w)]}."""
    raw = {}
    for c in STATS:
        if c in lines and c in MKT_W:
            raw[c] = fit_factor(own[c], lines[c])
    for combo, parts in COMBOS.items():                                 # a combo line speaks for parts with no line
        if combo in lines and not any(p in raw for p in parts):
            f = fit_factor(sum(own[p] for p in parts), lines[combo])
            for p in parts:
                raw[p] = f
    return raw


def blend_factors(own, raw, base=1.0):
    """The scale applied to each stat: MKT_W of the way from `base` (what he gets with no
    market: the bench scale) to the market's scale, itself marked down by MKT_SHADE."""
    out = {c: float(np.exp(MKT_W.get(c, 0.8) * np.log(f * MKT_SHADE) + (1 - MKT_W.get(c, 0.8)) * np.log(base)))
           for c, f in raw.items()}
    g = base
    if raw and REST_W:
        # the rest of his line follows the others part of the way (more minutes lift everything)
        wt = {c: abs(PTS_W[STATS.index(c)]) * max(float(own[c].mean()), 0.01) for c in raw}
        g = base * float(np.exp(REST_W * sum(wt[c] * np.log(out[c] / base) for c in raw) / sum(wt.values())))
    for c in STATS:
        out.setdefault(c, g)
    return out


def market_factors(own, lines, base=1.0):
    """({stat: scale} for every stat, {stat: the market's own scale})."""
    raw = market_raw(own, lines)
    return blend_factors(own, raw, base), raw


# ------------------------------------------------------------------ the slate
def run(board, sl, sims=10000, workers=8, seed=None, reuse=2 * 3600, log=print):
    """sl: slate.match()'d salary rows. Returns (table, X): table = sl plus projection columns
    (row order kept); X[sims, players] float32 DraftKings points (0 for unmatched players)."""
    data.REUSE = reuse
    PR.PREV_SEASON_W = MIN_PREV_W
    P, T = data.player_logs(), data.team_logs()
    # nothing from the slate's own day: the game logs list games in progress, and a run during or
    # after them must project from what was known before the first tip
    day = min(sl.date)
    P, T = P[P.GAME_DATE < day], T[T.GAME_DATE < day]
    L = data.all_lines(data.SEASONS)
    book = PR.PlayerBook(P)
    game_ids = set(sl.game)
    # DraftKings' own tags: OUT is final; a softer tag only matters when the injury report has nothing
    force = {int(r.pid): 0.0 for r in sl.itertuples() if r.pid >= 0 and r.p_dk == 0.0}
    s0 = R.build_slate(board, P, T, L, book, only=game_ids)
    for r in sl.itertuples():
        if r.pid >= 0 and 0.0 < r.p_dk < 1.0 and r.pid not in s0["inj"]:
            force[int(r.pid)] = r.p_dk
    S = R.build_slate(board, P, T, L, book, only=game_ids, p_force=force) if force else s0
    games, markets = S["games"], S["markets"]
    found = {m["id"] for m in S["metas"]}
    if game_ids - found:
        log(f"  not on the board (no projections for these games): {sorted(game_ids - found)}")
    if not games:
        return None, None, None
    base = int(pd.Timestamp(S["metas"][0]["date"]).strftime("%Y%m%d")) if seed is None else seed
    sim.anchor(games, markets, workers, base)
    res = sim.simulate(games, sims, workers, base + 17)
    lines = market_lines(board.get("props", []), found)
    rng = np.random.default_rng(base)

    where = {}                                                          # pid -> (game index, player index)
    for gi, g in enumerate(games):
        for pid, pi in g.pidx.items():
            where[int(pid)] = (gi, pi)
    priced = {}                                                         # game index -> players the books have lines on
    for pid in lines:
        if pid in where:
            priced[where[pid][0]] = priced.get(where[pid][0], 0) + 1
    ref_total = average_total(L, day)
    home_of = {gi: m["home"] for gi, m in enumerate(S["metas"])}
    n = len(sl)
    X = np.zeros((sims, n), dtype=np.float32)
    ACT = np.zeros((sims, n), dtype=bool)
    cols = {k: np.zeros(n) for k in ["proj", "sd", "p10", "p25", "p50", "p75", "p90", "p_play", "min", "mkt", "sim_proj",
                                     "boom", "bust"] + STATS + ["f_" + c for c in STATS]}
    cols["p_tag"] = np.ones(n)
    cols["lines"] = np.zeros(n, dtype=int)
    cols["starter"] = np.zeros(n, dtype=bool)
    cols["priced"] = np.zeros(n, dtype=bool)          # the books have lines up for his game
    for j, r in enumerate(sl.itertuples()):
        if r.pid < 0 or r.pid not in where:
            continue
        gi, pi = where[r.pid]
        st = res[gi][1]
        raw = st[:, [pi * E.NSTAT + c for c in COL]].astype(np.float32)          # [sims, 7]
        act = st[:, pi * E.NSTAT + E.ACT] == 1
        mins = st[:, pi * E.NSTAT + E.MIN]
        ACT[:, j] = act
        cols["p_tag"][j] = S["tag"].get(r.pid, 1.0)
        cols["p_play"][j] = act.mean()
        cols["min"][j] = mins[act].mean() if act.any() else 0.0
        cols["starter"][j] = r.pid in S["starters"]
        base = float(np.interp(cols["min"][j], BENCH[0], BENCH[1]))      # by size of role (close to 1: see backtest.py)
        gm = markets[gi]
        if gm and gm.get("total") is not None and gm.get("spread") is not None:
            fav = gm["spread"] if r.team == home_of[gi] else -gm["spread"]
            base *= float(game_scale(gm["total"] - ref_total, fav, cols["min"][j]))
        pl = lines.get(int(r.pid))
        cols["priced"][j] = priced.get(gi, 0) >= PRICED_GAME
        if not pl and cols["priced"][j] and act.any():
            base *= float(np.interp(dk_points(raw[act]).mean() * base, NOLINE[0], NOLINE[1]))
        cols["sim_proj"][j] = dk_points(raw).mean() * base
        f = {}
        if pl and act.sum() >= 100:
            own = {c: raw[act, k].astype(np.int64) for k, c in enumerate(STATS)}
            f, mk = market_factors(own, pl, base)
            cols["lines"][j] = len(mk)
        fv = np.array([f.get(c, base) for c in STATS], dtype=np.float32)
        role = rng.lognormal(-ROLE_SD ** 2 / 2, ROLE_SD, size=(sims, 1)).astype(np.float32)
        S_ = raw * fv * role
        x = dk_points(S_).astype(np.float32)
        X[:, j] = x
        cols["proj"][j], cols["sd"][j] = x.mean(), x.std()
        # the pros' yardsticks: bust = short of 5 points per $1,000, boom = 10 past it (a tournament night)
        cols["bust"][j] = (x < 5.0 * r.salary / 1000).mean()
        cols["boom"][j] = (x >= 5.0 * r.salary / 1000 + 10).mean()
        on = x[act] if act.sum() >= 100 else x
        for q in (10, 25, 50, 75, 90):
            cols[f"p{q}"][j] = np.percentile(on, q)
        for k, c in enumerate(STATS):
            cols[c][j] = S_[act, k].mean() if act.any() else 0.0
            cols["f_" + c][j] = fv[k]
        cols["mkt"][j] = x.mean() / max(cols["sim_proj"][j], 1e-6) if cols["lines"][j] else 1.0
    table = sl.assign(**cols)
    table["value"] = table.proj / table.salary * 1000
    info = {"games": [{"id": m["id"], "home": m["home"], "away": m["away"], "market": mk, "priced": priced.get(gi, 0) >= PRICED_GAME,
                       "sim_home": float(sc[:, 0].mean()), "sim_away": float(sc[:, 1].mean())}
                      for gi, (m, mk, (sc, _)) in enumerate(zip(S["metas"], markets, res))],
            "out": {m["id"]: m.get("out", {}) for m in S["metas"]}, "act": ACT}
    return table, X, info
