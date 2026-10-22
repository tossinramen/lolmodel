"""Player-prop parlays from the game sims (the NFL twin of nba/nbasim/parlay.py).

Legs are one book's overs (FanDuel or DraftKings, main and alt ladders) on
rushing / receiving yards, receptions and anytime TD (no QB passing legs),
three different players a parlay; each book gets its own parlays. Each leg's chance is a fitted blend of the book's price
and the sims' chance (blend.json, fit by python -m nflsim.props_bt on
real FanDuel and DraftKings prices); a parlay's chance multiplies its legs'
and adjusts for how often the three hit together in the sims. Picks:

  safe   most likely to hit between +100 and +150 (decimal 2.0-2.5)
  big    most likely to hit at ~+250 to +450
"""
import itertools
import json
import math
from pathlib import Path

import numpy as np

from . import engine

# no QB passing legs: on passing yards / TDs the sims made the books' prices worse, not better
# (python -m nflsim.props_bt, 2025), and the blend ran overconfident on them
LEG_CATS = ("ryd", "reyd", "rec", "td", "rry")
BOOKS = {"FD": "fanduel", "DK": "draftkings"}      # board code -> blend.json key
MIN_PLAY = 0.9           # legs only from players this likely to suit up
LEG_ODDS = (1.04, 3.0)   # decimal odds a single leg may have
WINDOWS = {"safe": (2.001, 2.499), "big": (3.5, 5.5)}   # safe: over +100, under +150 (a daily boost)
CORR = (0.6, 1.6)        # bounds on the sims' together-vs-apart factor
BLEND_PATH = Path(__file__).with_name("blend.json")
DEFAULT_BLEND = {"a": 0.0, "b_price": 0.8, "b_sims": 0.2}


def dec(american):
    return 1 + american / 100 if american > 0 else 1 + 100 / -american


def american(d):
    return int(round((d - 1) * 100)) if d >= 2 else int(round(-100 / (d - 1)))


def logit(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


_BLEND = None


def blend(p_sims, d, book="fanduel", cat="_all"):
    """The leg's chance from the sims' chance and the book's decimal price: the per-stat logistic
    fit and isotonic recalibration in blend.json (python -m nflsim.props_bt)."""
    global _BLEND
    if _BLEND is None:
        _BLEND = json.loads(BLEND_PATH.read_text()) if BLEND_PATH.exists() else {}
    w = _BLEND.get(book) or _BLEND.get("fanduel")
    if not w or "coef" not in w:
        z = DEFAULT_BLEND["a"] + DEFAULT_BLEND["b_price"] * logit(1 / d) + DEFAULT_BLEND["b_sims"] * logit(p_sims)
        return 1 / (1 + math.exp(-z))
    a, bp, bs = w["coef"].get(cat) or w["coef"]["_all"]
    p = 1 / (1 + math.exp(-(a + bp * logit(1 / d) + bs * logit(p_sims))))
    return float(np.interp(p, w["iso"]["x"], w["iso"]["y"])) if w.get("iso") else p


def game_legs(g, stats, offers, gid, names, book="FD"):
    """Every over this book ("FD"/"DK") offers in the game that a parlay could use. offers: [{pid, cat, line, o}]."""
    from .run import stat_col
    legs = []
    team = {pid: s.team for s in g.sides for pid in [s.qb, s.qb2, *s.rec, *s.rush] if pid}
    for o in offers:
        if o["cat"] not in LEG_CATS or o.get("o") is None or o["pid"] not in g.pidx:
            continue
        d = dec(o["o"])
        if not LEG_ODDS[0] <= d <= LEG_ODDS[1]:
            continue
        pi = g.pidx[o["pid"]]
        on = stats[:, pi * engine.NSTAT + engine.ACT] == 1
        if on.mean() < MIN_PLAY:
            continue
        x = stat_col(stats, pi, o["cat"])
        hit = (x > o["line"]) & on
        p_sim = float(hit.sum() / on.sum())
        legs.append({"gid": gid, "book": book, "pid": o["pid"], "n": names.get(o["pid"], o["pid"]), "t": team.get(o["pid"], ""),
                     "cat": o["cat"], "line": float(o["line"]), "o": int(o["o"]), "d": d, "p_sim": round(p_sim, 4),
                     "p_fd": round(1 / d, 4), "p": round(blend(p_sim, d, BOOKS[book], o["cat"]), 4), "_hit": hit, "_on": on})
    return legs


def prune(legs, per=2):
    """Per player and odds band, the legs with the best expected return (p x odds)."""
    bands = (1.0, 1.2, 1.4, 1.7, 2.2, 9.9)
    keep = {}
    for lg in legs:
        b = next(i for i in range(len(bands) - 1) if lg["d"] < bands[i + 1])
        keep.setdefault((lg["pid"], b), []).append(lg)
    out = []
    for v in keep.values():
        out += sorted(v, key=lambda lg: -lg["p"] * lg["d"])[:per]
    return out


def together(legs3):
    on = legs3[0]["_on"] & legs3[1]["_on"] & legs3[2]["_on"]
    if on.sum() < 200:
        return 1.0
    ps = [lg["_hit"][on].mean() for lg in legs3]
    if min(ps) <= 0:
        return 1.0
    joint = (legs3[0]["_hit"] & legs3[1]["_hit"] & legs3[2]["_hit"])[on].mean()
    return float(np.clip(joint / np.prod(ps), *CORR))


def public(lg):
    return {k: v for k, v in lg.items() if not k.startswith("_")}


def choose(legs, window, same_game, top=300):
    """The three legs (different players; different games unless same_game) most likely to all hit,
    their combined odds inside the window."""
    if len(legs) < 3:
        return None
    lo, hi = window
    idx = np.array(list(itertools.combinations(range(len(legs)), 3)), dtype=np.int32)
    pid = np.array([lg["pid"] for lg in legs])
    gid = np.array([lg["gid"] for lg in legs])
    d = np.array([lg["d"] for lg in legs])
    p = np.array([lg["p"] for lg in legs])
    a, b, c = idx.T
    ok = (pid[a] != pid[b]) & (pid[a] != pid[c]) & (pid[b] != pid[c])
    if not same_game:
        ok &= (gid[a] != gid[b]) & (gid[a] != gid[c]) & (gid[b] != gid[c])
    D = d[a] * d[b] * d[c]
    ok &= (D >= lo) & (D <= hi)
    if not ok.any():
        return None
    idx, D = idx[ok], D[ok]
    P = p[idx].prod(axis=1)
    scored = []
    for k in np.argsort(-P)[:top]:
        trio = tuple(legs[i] for i in idx[k])
        f = together(trio) if same_game else 1.0
        # the book prices same-game correlation into its parlay odds, so a
        # together-bonus isn't counted when choosing (a together-penalty is)
        scored.append((P[k] * min(f, 1.0), P[k] * f, D[k], trio, f))
    _, p, d, trio, f = max(scored, key=lambda t: (t[0], -t[2]))
    p, d = float(p), float(d)
    return {"p": round(p, 4), "p_fd": round(float(np.prod([lg["p_fd"] for lg in trio])), 4), "d": round(d, 3),
            "odds": american(d), "corr": round(f, 3), "same_game": same_game,
            "legs": [public(lg) for lg in sorted(trio, key=lambda lg: (lg["gid"], lg["t"], -lg["p"]))]}


def game_parlays(legs):
    legs = prune(legs)
    return {k: choose(legs, w, same_game=True) for k, w in WINDOWS.items()}


def slate_parlays(all_legs, by_book=True):
    """Across the week's games: three legs from three different games (a plain parlay).
    {book: {kind: parlay}} (by_book=False: one {kind: parlay} from whatever legs are given)."""
    if by_book:
        out = {}
        for book in BOOKS:
            got = slate_parlays([lg for lg in all_legs if lg.get("book") == book], by_book=False)
            if got:
                out[book] = got
        return out or None
    by_game = {}
    for lg in all_legs:
        by_game.setdefault(lg["gid"], []).append(lg)
    if len(by_game) < 3:
        return None
    pool = []
    for v in by_game.values():
        pool += sorted(prune(v), key=lambda lg: -lg["p"] * lg["d"])[:12]
    return {k: choose(pool, w, same_game=False) for k, w in WINDOWS.items()}


# ------------------------------------------------------------------ log + grading
def _log_path():
    from nflprops import config
    return config.ROOT.parent / "lol-site" / "public" / "nfl_parlays.json"


def _read_log():
    p = _log_path()
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {"weeks": {}}


def _write_log(j):
    p = _log_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(j, separators=(",", ":")), encoding="utf-8")
    tmp.replace(p)


def log_picks(week_key, games, slate, kickoffs):
    """Record the week's parlays for grading: games {gid: {book: {kind: parlay}}}, slate {book: {kind: parlay}}.
    A game's picks freeze at its kickoff; a slate pick once any of its games starts."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    started = lambda gid: kickoffs.get(gid) is not None and kickoffs[gid] <= now
    j = _read_log()
    rec = j["weeks"].setdefault(week_key, {"games": {}, "slate": {}})
    for gid, books in games.items():
        if books and not started(gid):
            rec["games"][gid] = books
    for book, pars in (slate or {}).items():
        for kind, par in (pars or {}).items():
            old = rec["slate"].get(book, {}).get(kind)
            if par is None or (old and any(started(lg["gid"]) for lg in old["legs"])):
                continue
            rec["slate"].setdefault(book, {})[kind] = par
    _write_log(j)


def grade(sched, weekly, snapped):
    """Fill in results once games are final. sched: nflverse schedule; weekly: player stats;
    snapped: {(game_id, player_id)} with an offensive snap (else the leg is void)."""
    j = _read_log()
    gid_of = {f"{r.gameday}_{r.away_team}_{r.home_team}": (r.game_id, r.result == r.result)
              for r in sched.itertuples()}
    stat = {}
    for r in weekly.itertuples():
        v = {"pyd": r.passing_yards, "ryd": r.rushing_yards, "reyd": r.receiving_yards, "rec": r.receptions,
             "ptd": r.passing_tds, "td": (r.rushing_tds or 0) + (r.receiving_tds or 0)}
        v = {k: float(x or 0) for k, x in v.items()}
        v["rry"] = v["ryd"] + v["reyd"]
        stat[(r.game_id, r.player_id)] = v
    changed = False
    for rec in j["weeks"].values():
        pars = [one for books in rec["games"].values() for pars_ in books.values() for one in (pars_ or {}).values() if one]
        pars += [one for pars_ in rec["slate"].values() for one in (pars_ or {}).values() if one]
        for one in pars:
            if one.get("result"):
                continue
            res = []
            for lg in one["legs"]:
                gid, final = gid_of.get(lg["gid"], (None, False))
                if not final:
                    res.append(None)
                    continue
                if (gid, lg["pid"]) not in snapped:
                    lg["result"] = "V"
                else:
                    y = stat.get((gid, lg["pid"]), {}).get(lg["cat"], 0.0)
                    lg["actual"] = int(y)
                    lg["result"] = "W" if y > lg["line"] else "L"
                res.append(lg["result"])
            if "L" in res:
                one["result"] = "L"
            elif None not in res:
                one["result"] = "W" if "W" in res else "V"
            changed = changed or bool(one.get("result"))
    if changed:
        _write_log(j)
    return j


def backtest_note():
    """The props backtest's parlay record, for the page (blend.json's "backtest")."""
    if not BLEND_PATH.exists():
        return None
    return json.loads(BLEND_PATH.read_text()).get("backtest")
