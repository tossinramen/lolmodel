"""Player-prop parlays from the game sims.

Legs are one book's overs (FanDuel or DraftKings, main and alt lines) on points,
rebounds, assists and their combos, three different players a parlay; each book
gets its own parlays from its own prices. Each leg's chance blends:

  - the sims: how often he clears the line in the sims he plays in,
    recalibrated on a season of backtests (the sims run a little hot on
    overs; leg_cal.json, refit with --fit);
  - the book's own price. Books are sharp on player lines, so the two are
    combined by a logistic fit on real FanDuel and DraftKings prices and
    results (blend.json, fit by python -m nbasim.props_bt).

A parlay's chance is the product of its legs' chances times how much more
(or less) often they hit together than apart in the sims (same pace, same
blowout, teammates sharing shots). Picks:

  safe   most likely to hit between +100 and +150 (decimal 2.0-2.5)
  big    most likely to hit at ~+250 to +450
  daily  the day's most likely same-game parlay of each kind

    python -m nbasim.parlay --fit      # refit leg_cal.json from nbasim.backtest's legs
    python -m nbasim.parlay --grade    # grade logged parlays (past.py also does this)
"""
import argparse
import itertools
import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd

from nbaprops import config

from . import data
from . import engine as E
from . import sim

LEG_CATS = ("pts", "reb", "ast", "pr", "pa", "ra", "pra")
BOOKS = {"FD": "fanduel", "DK": "draftkings"}      # board code -> blend.json key
MIN_PLAY = 0.9           # legs only from players this likely to play...
MIN_MIN = 18.0           # ...and to play this many minutes
# starters only: bench players' legs hit less often than their chances said in both priced seasons, and
# three-starter parlays did best (python -m nbasim.parlay_lab / parlay_rules)
STARTERS_ONLY = True
LEG_ODDS = (1.10, 3.0)   # decimal odds a single leg may have (no leg shorter than -1000)
WINDOWS = {"safe": (2.001, 2.499), "big": (3.5, 5.5)}   # safe: over +100, under +150 (a daily boost)
CORR = (0.6, 1.6)        # bounds on the sims' together-vs-apart factor
CAL_PATH = Path(__file__).with_name("leg_cal.json")
BLEND_PATH = Path(__file__).with_name("blend.json")
DEFAULT_BLEND = {"a": 0.0, "b_price": 0.8, "b_sims": 0.2}
LOG_JSON = config.ROOT.parent / "lol-site" / "public" / "nba_parlays.json"
LEG_LOG = data.CACHE / "legs_log"


# ------------------------------------------------------------------ odds
def dec(american):
    return 1 + american / 100 if american > 0 else 1 + 100 / -american


def american(d):
    return int(round((d - 1) * 100)) if d >= 2 else int(round(-100 / (d - 1)))


def logit(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


_BLEND = None


def blend(p_sim, p_cal, d, book="fanduel", cat="_all"):
    """A leg's chance from the sims' chance and the book's decimal price: the logistic fit
    (per stat) and isotonic recalibration in blend.json (python -m nbasim.props_bt)."""
    global _BLEND
    if _BLEND is None:
        _BLEND = json.loads(BLEND_PATH.read_text()) if BLEND_PATH.exists() else {}
    w = _BLEND.get(book) or _BLEND.get("fanduel")
    if not w or "coef" not in w:
        a, bp, bs = DEFAULT_BLEND["a"], DEFAULT_BLEND["b_price"], DEFAULT_BLEND["b_sims"]
        return 1 / (1 + math.exp(-(a + bp * logit(1 / d) + bs * logit(p_cal))))
    a, bp, bs = w["coef"].get(cat) or w["coef"]["_all"]
    z = a + bp * logit(1 / d) + bs * logit(p_cal if w.get("sims") == "cal" else p_sim)
    p = 1 / (1 + math.exp(-z))
    return float(np.interp(p, w["iso"]["x"], w["iso"]["y"])) if w.get("iso") else p


# ------------------------------------------------------------------ calibration
_CAL = None


def calibrate(cat, p):
    """Sim chance -> how often such legs hit in the backtest (identity if never fit)."""
    global _CAL
    if _CAL is None:
        _CAL = json.loads(CAL_PATH.read_text()) if CAL_PATH.exists() else {}
    c = _CAL.get(cat)
    return float(np.interp(p, c["x"], c["y"])) if c else p


def pav(y, w):
    """Pool-adjacent-violators: the closest non-decreasing sequence."""
    blocks = []
    for v, n in zip(y, w):
        blocks.append([v * n, n, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            s, n2, k = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += n2
            blocks[-1][2] += k
    out = []
    for s, n, k in blocks:
        out += [s / n] * k
    return out


def fit(paths):
    """Isotonic map per category from backtest legs (sim chance, hit), in 40 bins."""
    L = pd.concat([pd.read_parquet(p) for p in paths], ignore_index=True)
    cal = {}
    for c, x in L.groupby("cat"):
        b = x.groupby(pd.qcut(x.p, 40, duplicates="drop"), observed=True).agg(p=("p", "mean"), hit=("hit", "mean"),
                                                                              n=("p", "size"))
        y = pav(b.hit.tolist(), b.n.tolist())
        cal[c] = {"x": [0.0] + [round(v, 4) for v in b.p] + [1.0], "y": [0.0] + [round(v, 4) for v in y] + [1.0],
                  "n": int(len(x))}
    CAL_PATH.write_text(json.dumps(cal))
    return cal


# ------------------------------------------------------------------ legs
def game_legs(g, stats, props, names, gid, book="FD"):
    """Every over this book offers in the game that a parlay could use, with its chances
    (props: the board's for this game; book: "FD" or "DK")."""
    legs = []
    act = {pid: stats[:, pi * E.NSTAT + E.ACT] == 1 for pid, pi in g.pidx.items()}
    team = {p["pid"]: s.team for s in g.sides for p in s.players}
    first5 = set()
    for s in g.sides:            # the expected starters (Rotowire), else the five biggest projected roles
        st = [p["pid"] for p in s.players if p.get("starter")]
        first5 |= set(st if len(st) >= 5 else [p["pid"] for p in sorted(s.players, key=lambda p: -p["min"])[:5]])
    for pr in props:
        if pr["cat"] not in LEG_CATS:
            continue
        pid = int(pr["pid"])
        fd = next((b for b in pr.get("books", []) if b.get("b") == book and b.get("o") is not None), None)
        if fd is None or pid not in g.pidx or (STARTERS_ONLY and pid not in first5):
            continue
        d = dec(fd["o"])
        if not LEG_ODDS[0] <= d <= LEG_ODDS[1]:
            continue
        pi = g.pidx[pid]
        on = act[pid]
        if on.mean() < MIN_PLAY:
            continue
        mins = stats[on, pi * E.NSTAT + E.MIN]
        if mins.mean() < MIN_MIN:
            continue
        x = sim.col(stats, pi, pr["cat"])
        hit = (x > pr["line"]) & on
        p_sim = float(hit.sum() / on.sum())
        p_cal = calibrate(pr["cat"], p_sim)
        p_fd = 1 / d                                   # the price's chance, margin included
        legs.append({"gid": gid, "book": book, "pid": pid, "n": names.get(str(pid), str(pid)), "t": team[pid], "cat": pr["cat"],
                     "line": float(pr["line"]), "main": bool(pr.get("main")), "o": int(fd["o"]), "d": d,
                     "p_sim": round(p_sim, 4), "p_cal": round(p_cal, 4), "p_fd": round(p_fd, 4),
                     "p": round(blend(p_sim, p_cal, d, BOOKS[book], pr["cat"]), 4), "_hit": hit, "_on": on})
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
    """Sims' factor: P(all three hit) / product of each hitting, over sims all three play."""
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


def value_legs(legs, min_ev=0.03, top=3):
    """Single overs the blend rates at least min_ev above the price: the best line per player, best first.
    (Backtest: such overs returned +5% to +28% in 2025-26 and 2024-25; small samples, see blend.json.)"""
    best = {}
    for lg in legs:
        ev = lg["p"] * lg["d"] - 1
        if ev >= min_ev and (lg["pid"] not in best or ev > best[lg["pid"]][0]):
            best[lg["pid"]] = (ev, lg)
    out = sorted(best.values(), key=lambda t: -t[0])[:top]
    return [{**public(lg), "ev": round(ev, 4)} for ev, lg in out]


def game_parlays(legs):
    legs = prune(legs)
    return {k: choose(legs, w, same_game=True) for k, w in WINDOWS.items()}


def daily_parlays(game_par):
    """Per date and book: the day's most likely same-game parlay of each kind (all three legs from
    one game). game_par: {gid: {book: {kind: parlay}}} -> {date: {book: {kind: parlay}}}"""
    out = {}
    for gid, books in game_par.items():
        for book, pars in (books or {}).items():
            for kind, par in (pars or {}).items():
                day = out.setdefault(gid[:10], {}).setdefault(book, {})
                if par and (kind not in day or par["p"] > day[kind]["p"]):
                    day[kind] = par
    return out


# ------------------------------------------------------------------ log + grading
def _read_log():
    if not LOG_JSON.exists():
        return {"days": {}}
    j = json.loads(LOG_JSON.read_text(encoding="utf-8"))
    if j.get("sealed"):
        from .seal import unseal
        j = unseal(j)
    return j


def _write_log(j):
    tmp = LOG_JSON.with_suffix(".tmp")
    tmp.write_text(json.dumps(j, separators=(",", ":")), encoding="utf-8")
    tmp.replace(LOG_JSON)
    from .seal import seal_file
    seal_file(LOG_JSON)


def log_picks(games, daily, tipoffs, all_legs):
    """Record the parlays for grading: games {gid: {book: {kind: parlay}}}, daily {date: {book: {kind: parlay}}}.
    A game's picks are frozen once it tips; a daily one once any of its games has."""
    now = datetime.now(timezone.utc)
    started = lambda gid: tipoffs.get(gid) is not None and tipoffs[gid] <= now
    j = _read_log()
    day_of = lambda d: j["days"].setdefault(d, {"games": {}, "daily": {}})
    for gid, books in games.items():
        if not started(gid) and books:
            day_of(gid[:10])["games"][gid] = books
    for d, books in daily.items():
        rec = day_of(d)
        for book, pars in books.items():
            for k, par in pars.items():
                old = rec["daily"].get(book, {}).get(k)
                if par is None or (old and any(started(lg["gid"]) for lg in old["legs"])):
                    continue
                rec["daily"].setdefault(book, {})[k] = par
    _write_log(j)
    # every candidate leg with its chances, for refitting the blend once results are in
    LEG_LOG.mkdir(parents=True, exist_ok=True)
    for d in sorted({lg["gid"][:10] for lg in all_legs}):
        rows = [public(lg) for lg in all_legs if lg["gid"][:10] == d and not started(lg["gid"])]
        if rows:
            pd.DataFrame(rows).to_parquet(LEG_LOG / f"{d}.parquet")


def parlays_in(rec):
    """(scope, book, kind, parlay) for every parlay logged on a day."""
    for books in rec["games"].values():
        for book, pars in books.items():
            for kind, one in (pars or {}).items():
                if one:
                    yield "game", book, kind, one
    for book, pars in rec["daily"].items():
        for kind, one in (pars or {}).items():
            if one:
                yield "daily", book, kind, one


def grade(P):
    """Fill in results for logged parlays whose games are final (P: player logs). Returns the log."""
    j = _read_log()
    if not j["days"]:
        return j
    P = P[P.SEASON == data.CURRENT]
    dates = P.GAME_DATE.astype(str).str[:10].to_numpy()
    box = {}
    for d, r in zip(dates, P.itertuples()):
        v = {"pts": r.PTS, "reb": r.REB, "ast": r.AST, "min": r.MIN}
        v.update(pr=v["pts"] + v["reb"], pa=v["pts"] + v["ast"], ra=v["reb"] + v["ast"],
                 pra=v["pts"] + v["reb"] + v["ast"])
        box[(d, int(r.PLAYER_ID))] = v
    final = set(zip(dates, P.TEAM_ABBREVIATION))          # (date, team) with a box score
    changed = False
    for rec in j["days"].values():
        for _, _, _, one in parlays_in(rec):
            if one.get("result"):
                continue
            res = []
            for lg in one["legs"]:
                d, away, home = lg["gid"].split("_")
                if (d, away) not in final or (d, home) not in final:
                    res.append(None)
                    continue
                b = box.get((d, lg["pid"]))
                if b is None or not b["min"]:
                    lg["result"] = "V"                     # didn't play: the leg is void
                else:
                    lg["actual"] = int(b[lg["cat"]])
                    lg["result"] = "W" if b[lg["cat"]] > lg["line"] else "L"
                res.append(lg["result"])
            if "L" in res:
                one["result"] = "L"
            elif None not in res:
                one["result"] = "W" if "W" in res else "V"
            changed = changed or bool(one.get("result"))
    if changed:
        _write_log(j)
    return j


def record(j):
    """Win-loss per scope, book and kind (game_FD_safe, daily_DK_big, ...): chance given, units at the odds."""
    out = {}
    for rec in j["days"].values():
        for scope, book, kind, one in parlays_in(rec):
            if one.get("result") not in ("W", "L"):
                continue
            r = out.setdefault(f"{scope}_{book}_{kind}", {"w": 0, "l": 0, "p_sum": 0.0, "units": 0.0})
            r["w" if one["result"] == "W" else "l"] += 1
            r["p_sum"] += one["p"]
            r["units"] += (one["d"] - 1) if one["result"] == "W" else -1.0
    for r in out.values():
        n = r["w"] + r["l"]
        r["expected"] = round(r.pop("p_sum") / n, 3) if n else None
        r["units"] = round(r["units"], 2)
    return out


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--fit", action="store_true", help="refit leg_cal.json from bt_legs_*.parquet")
    ap.add_argument("--grade", action="store_true")
    args = ap.parse_args()
    if args.fit:
        paths = sorted(data.CACHE.glob("bt_legs_20??-??.parquet"))
        cal = fit(paths)
        print(f"leg_cal.json from {', '.join(p.name for p in paths)}")
        for c, v in cal.items():
            pts = "  ".join(f"{x:.2f}->{np.interp(x, v['x'], v['y']):.2f}" for x in (0.5, 0.7, 0.8, 0.9, 0.95))
            print(f"  {c:<4} n={v['n']:>7}  {pts}")
    if args.grade:
        j = grade(data.player_logs([data.CURRENT]))
        for k, r in record(j).items():
            print(f"  {k:<14} {r['w']}-{r['l']}  (expected {r['expected']:.0%})  units {r['units']:+.2f}")


if __name__ == "__main__":
    main()


def backtest_note():
    """The props backtest's parlay record on real FanDuel prices, for the page (blend.json's "backtest")."""
    if not BLEND_PATH.exists():
        return None
    return json.loads(BLEND_PATH.read_text()).get("backtest")
