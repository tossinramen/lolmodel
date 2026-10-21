"""Shared machinery: build a game's sides, anchor it to the market, run sims in parallel, summarize."""
import pickle
import random
from concurrent.futures import ProcessPoolExecutor

import numpy as np

from . import engine as E
from . import params as PR

CHUNK = 500
PTS_PER_MULT = 95.0      # a side's points per unit of shooting multiplier (measured on the engine)
CATS = {"pts": (E.PTS,), "reb": (E.REB,), "ast": (E.AST,), "fg3m": (E.FG3M,), "stl": (E.STL,), "blk": (E.BLK,),
        "tov": (E.TOV,), "fgm": (E.FGM,), "fga": (E.FGA,), "fg3a": (E.FG3A,), "ftm": (E.FTM,),
        "pra": (E.PTS, E.REB, E.AST), "pr": (E.PTS, E.REB), "pa": (E.PTS, E.AST), "ra": (E.REB, E.AST),
        "stocks": (E.STL, E.BLK)}

_GAMES = None


def build_game(book, T, d, home, away, rosters, p_play=None, min_override=None, neutral=False, starters=None):
    """rosters: {team: [player ids expected to dress]}; p_play: {pid: chance he plays};
    starters: ids expected to start (else the five biggest projected roles)."""
    sides = []
    for team, opp in ((home, away), (away, home)):
        pl = []
        for pid in rosters.get(team, []):
            x = book.rates(pid, d)
            if x is None:
                x = rookie_rates()
            x = dict(x, pid=pid, p_play=(p_play or {}).get(pid, 1.0), starter=pid in (starters or ()))
            if min_override and pid in min_override:
                x["min"] = min_override[pid]
            pl.append(x)
        sides.append(E.Side(team, pl, PR.team_inputs(T, d, team, opp)))
    return E.Game(sides[0], sides[1], neutral)


def rookie_rates():
    """A player with no NBA games yet: a bench-sized role at league-average rates."""
    return {"min": 10.0, "min_sd": 6.0, "use": 0.42, "p_tov": 0.13, "p_ft": 0.09, "p3": 0.38,
            "fg2": 0.52, "fg3": 0.34, "ft": 0.74, "oreb": 0.04, "dreb": 0.12, "ast": 0.07,
            "stl": 0.025, "blk": 0.018, "games": 0}


def _init(blob):
    global _GAMES
    _GAMES = pickle.loads(blob)


def seed_of(base, gi, j):
    return base + gi * 1_000_000 + j


def _calib(task):
    gi, th, ta, n, iters, base = task
    g = _GAMES[gi]
    for it in range(iters):
        h = a = 0.0
        for k in range(n):
            sc, _ = g.run(random.Random(seed_of(base + 777 + it, gi, k)))
            h += sc[0]
            a += sc[1]
        g.adj[0] *= 1 + (th - h / n) / PTS_PER_MULT
        g.adj[1] *= 1 + (ta - a / n) / PTS_PER_MULT
    return gi, list(g.adj)


def anchor(games, markets, workers, base, n=300, iters=3):
    """Shift each offence's shooting until the sims average the market's
    implied scores: home = (total + spread) / 2, spread = home favoured by."""
    tasks = []
    for gi, (g, mk) in enumerate(zip(games, markets)):
        if mk and mk.get("spread") is not None and mk.get("total") is not None:
            th = (mk["total"] + mk["spread"]) / 2
            tasks.append((gi, th, mk["total"] - th, n, iters, base))
    if not tasks:
        return
    with ProcessPoolExecutor(max_workers=workers, initializer=_init, initargs=(pickle.dumps(games),)) as ex:
        for gi, adj in ex.map(_calib, tasks):
            games[gi].adj = adj


def _work(task):
    gi, start, n, base = task
    g = _GAMES[gi]
    sc = np.zeros((n, 2), np.int16)
    st = np.zeros((n, len(g.players) * E.NSTAT), np.int16)
    for k in range(n):
        s, x = g.run(random.Random(seed_of(base, gi, start + k)))
        sc[k] = s
        st[k] = x
    return gi, start, sc, st


def simulate(games, n, workers, base):
    out = [(np.zeros((n, 2), np.int16), np.zeros((n, len(g.players) * E.NSTAT), np.int16)) for g in games]
    tasks = [(gi, s, min(CHUNK, n - s), base) for gi in range(len(games)) for s in range(0, n, CHUNK)]
    with ProcessPoolExecutor(max_workers=workers, initializer=_init, initargs=(pickle.dumps(games),)) as ex:
        for gi, s, sc, st in ex.map(_work, tasks):
            out[gi][0][s:s + len(sc)] = sc
            out[gi][1][s:s + len(st)] = st
    return out


def col(stats, pi, cat):
    return stats[:, [pi * E.NSTAT + c for c in CATS[cat]]].sum(axis=1).astype(np.int32)


def own_rows(stats, pi, min_rows=100):
    """The sims a player played in: props are void if he sits."""
    act = stats[:, pi * E.NSTAT + E.ACT] == 1
    return stats[act] if act.sum() >= min_rows else stats


def pit(x, y, u):
    return float((x < y).mean() + u * (x == y).mean())
