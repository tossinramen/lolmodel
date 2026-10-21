"""Simulate this week's games and write lol-site/public/nfl_sims.json.

    python -m nflsim.run                    # current week, 5,000 sims a game
    python -m nflsim.run 2026 7 --sims 2000
    python -m nflsim.run --refit            # refit parameters even if saved ones match

Every game is played N times snap by snap. For each game the output has win
probabilities, score and margin distributions, every player's stat
distribution with P(over) for the posted props, and the "typical" game: the
one sim (of the majority winner) whose score and key players sit closest to
their medians, replayed with its scoring plays and drive chart.
"""
import argparse
import json
import os
import pickle
import random
import sys
import time
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np

from nflprops import config
from nflprops import source as props_source

from . import data, engine, matchups, params as P
from .fit import fit_week

OUT_JSON = config.ROOT.parent / "lol-site" / "public" / "nfl_sims.json"
PARAMS_PKL = config.DATA_DIR / "sim_params.pkl"
CHUNK = 500

# prop category -> how to read it off a player's stat line
CATS = {
    "pyd": (engine.PY,), "ptd": (engine.PT,), "cmp": (engine.PC,), "att": (engine.PA,), "int": (engine.PI,),
    "ryd": (engine.RY,), "car": (engine.RA,), "rtd": (engine.RT,),
    "rec": (engine.RC,), "tgt": (engine.TG,), "reyd": (engine.RECY,), "retd": (engine.RECT,),
    "rry": (engine.RY, engine.RECY), "pry": (engine.PY, engine.RY), "td": (engine.RT, engine.RECT),
}
SHOW = {"QB": ["pyd", "ptd", "cmp", "att", "int", "ryd", "car", "pry"],
        "RB": ["ryd", "car", "rec", "reyd", "tgt", "rry"],
        "WR": ["rec", "reyd", "tgt", "ryd"],
        "TE": ["rec", "reyd", "tgt"]}

# box-score keys in engine stat order (PA, PC, PY, PT, PI, RA, RY, RT, TG, RC, RECY, RECT)
BOX = ["att", "cmp", "pyd", "ptd", "int", "car", "ryd", "rtd", "tgt", "rec", "reyd", "retd"]

_GAMES = None


def _init(blob, overrides=None):
    global _GAMES
    _GAMES = pickle.loads(blob)
    for k, v in (overrides or {}).items():      # engine settings under test (backtest)
        setattr(engine, k, v)


def seed_of(base, gi, j):
    return base + gi * 1_000_000 + j


def _work(task):
    gi, start, n, base = task
    g = _GAMES[gi]
    scores = np.zeros((n, 2), dtype=np.int16)
    stats = np.zeros((n, len(g.players) * engine.NSTAT), dtype=np.int16)
    for k in range(n):
        sc, st = g.run(random.Random(seed_of(base, gi, start + k)))
        scores[k] = sc
        stats[k] = st
    return gi, start, scores, stats


def simulate(games, n, workers, base, overrides=None):
    blob = pickle.dumps(games)
    out = [(np.zeros((n, 2), np.int16), np.zeros((n, len(g.players) * engine.NSTAT), np.int16)) for g in games]
    tasks = [(gi, s, min(CHUNK, n - s), base) for gi in range(len(games)) for s in range(0, n, CHUNK)]
    with ProcessPoolExecutor(max_workers=workers, initializer=_init, initargs=(blob, overrides)) as ex:
        for gi, s, sc, st in ex.map(_work, tasks):
            out[gi][0][s:s + len(sc)] = sc
            out[gi][1][s:s + len(st)] = st
    return out


# ------------------------------------------------------------------ summaries
def pct(a, qs=(10, 25, 50, 75, 90)):
    return [round(float(x), 1) for x in np.percentile(a, qs)]


def stat_col(stats, pi, cat):
    cols = [pi * engine.NSTAT + c for c in CATS[cat]]
    return stats[:, cols].sum(axis=1).astype(np.int32)


def american_to_prob(ml):
    if ml is None or ml != ml:
        return None
    return 100 / (ml + 100) if ml > 0 else -ml / (-ml + 100)


def team_of(g):
    home, away = g.sides
    return {p: (home.team if p in home.pl else away.team) for p in g.players}


def pos_of(g, pid):
    for s in g.sides:
        if pid in s.pl:
            return s.pl[pid]["pos"]
    return "WR"


def typical_index(g, scores, stats, winner):
    """The sim closest to the middle of everything: right winner, both scores
    near their medians, and the key players near theirs."""
    h, a = scores[:, 0].astype(float), scores[:, 1].astype(float)
    ok = (h > a) if winner == "home" else (a > h)
    if not ok.any():
        ok = np.ones(len(h), bool)
    z = lambda x: (x - np.median(x)) / max(float(np.std(x)), 1.0)
    d = 2.0 * (z(h) ** 2 + z(a) ** 2)
    keys = []
    for side in g.sides:
        pids = [p for p in side.pl if p in g.pidx]
        mean = lambda p, c: float(stat_col(stats, g.pidx[p], c).mean())
        qb = [p for p in pids if p == side.qb]
        rush = sorted(pids, key=lambda p: -mean(p, "ryd"))[:2]
        rec = sorted(pids, key=lambda p: -mean(p, "reyd"))[:3]
        keys += [(p, "pyd") for p in qb] + [(p, "ryd") for p in rush] + [(p, "reyd") for p in rec]
    if keys:
        d = d + np.mean([z(stat_col(stats, g.pidx[p], c).astype(float)) ** 2 for p, c in keys], axis=0)
    d[~ok] = np.inf
    return int(np.argmin(d))


def box_score(g, row, teams):
    out = {t: [] for t in teams}
    tmap = team_of(g)
    for p, pi in g.pidx.items():
        line = {k: int(row[pi * engine.NSTAT + i]) for i, k in enumerate(BOX)}
        if not any(line.values()):
            continue
        out[tmap[p]].append({"pid": p, "n": g.names.get(p, p), "p": pos_of(g, p), **line})
    for t in out:
        out[t].sort(key=lambda r: -(r["pyd"] + r["ryd"] + r["reyd"]))
    return out


def quarters(scores_log, home, away):
    q = {home: [0] * 4, away: [0] * 4}
    for e in scores_log:
        i = e["q"] - 1
        for t in (home, away):
            if len(q[t]) <= i:
                q[t] += [0] * (i + 1 - len(q[t]))
        q[e["team"]][i] += e["pts"]
    return q


def summarize(g, scores, stats, base, gi, props, market, board_id):
    meta = g.meta
    home, away = meta["home"], meta["away"]
    h, a = scores[:, 0].astype(int), scores[:, 1].astype(int)
    n = len(h)
    margin, total = h - a, h + a
    win = {"home": round(float((h > a).mean()), 4), "away": round(float((a > h).mean()), 4),
           "tie": round(float((h == a).mean()), 4)}
    winner = "home" if win["home"] >= win["away"] else "away"
    top = Counter(zip(h.tolist(), a.tolist())).most_common(6)

    # typical game, replayed with the recorder on
    ti = typical_index(g, scores, stats, winner)
    g.rec = {}
    sc, st = g.run(random.Random(seed_of(base, gi, ti)))
    rec, g.rec = g.rec, None
    assert sc[0] == h[ti] and sc[1] == a[ti], "replay diverged"
    typical = {"sim": ti + 1, "home": int(sc[0]), "away": int(sc[1]),
               "quarters": quarters(rec["scores"], home, away),
               "scores": rec["scores"], "drives": rec["drives"],
               "box": box_score(g, np.asarray(st), (home, away))}

    # players
    tmap = team_of(g)
    pprops = {}
    for pr in props:
        pprops.setdefault(pr["pid"], []).append(pr)
    players = []
    for p, pi in g.pidx.items():
        pos = pos_of(g, p)
        touches = stat_col(stats, pi, "att").mean() + stat_col(stats, pi, "car").mean() + stat_col(stats, pi, "tgt").mean()
        if touches < 0.4 and p not in pprops:
            continue
        line = {}
        for c in SHOW.get(pos, SHOW["WR"]):
            x = stat_col(stats, pi, c)
            m = float(x.mean())
            if m < (0.3 if c in ("ptd", "int", "cmp", "att", "car", "rec", "tgt") else 2.0) and c != SHOW[pos][0]:
                continue
            line[c] = {"m": round(m, 1), "q": pct(x)}
        tds = stat_col(stats, pi, "td")
        offers = []
        for pr in pprops.get(p, []):
            if pr["cat"] not in CATS:
                continue
            x = stat_col(stats, pi, pr["cat"])
            po = float((x > pr["line"]).mean())
            best = max((b.get("o") or -10_000 for b in pr.get("books", [])), default=None)
            offers.append({"cat": pr["cat"], "line": pr["line"], "over": round(po, 4), "main": bool(pr.get("main")),
                           "med": float(np.median(x)), "best_o": best if best and best > -10_000 else None})
        players.append({"pid": p, "n": g.names.get(p, p), "t": tmap[p], "p": pos, "s": line,
                        "td": round(float((tds >= 1).mean()), 4), "props": offers})
    players.sort(key=lambda r: (r["t"] != home, -(r["s"].get("pyd", {}).get("m", 0) +
                                                  r["s"].get("ryd", {}).get("m", 0) + r["s"].get("reyd", {}).get("m", 0))))

    out = {
        "id": board_id, "game_id": meta["game_id"], "home": home, "away": away,
        "date": meta["date"], "time": meta["time"], "sims": n, "win": win,
        "score": {"home": {"m": round(float(h.mean()), 1), "q": pct(h)},
                  "away": {"m": round(float(a.mean()), 1), "q": pct(a)},
                  "total": {"m": round(float(total.mean()), 1), "q": pct(total)},
                  "margin": {"m": round(float(margin.mean()), 1), "q": pct(margin)}},
        "top_scores": [{"home": int(x), "away": int(y), "p": round(c / n, 4)} for (x, y), c in top],
        "margin_hist": np.bincount(np.clip(margin, -40, 40) + 40, minlength=81).tolist(),
        "total_hist": np.bincount(np.clip(total, 0, 100), minlength=101).tolist(),
        "qb": {t: g.names.get(q, q) for t, q in meta["qb"].items()},
        "out": meta.get("out", {}),
        "typical": typical, "players": players,
    }
    if market:
        sp, tot = market.get("spread"), market.get("total")
        mh, ma = american_to_prob(market.get("ml_home")), american_to_prob(market.get("ml_away"))
        out["market"] = {
            "spread": sp, "total": tot,
            "win_home": round(mh / (mh + ma), 4) if mh and ma else None,
            "home_cover": round(float((margin > sp).mean()), 4) if sp is not None else None,
            "push": round(float((margin == sp).mean()), 4) if sp is not None else None,
            "over": round(float((total > tot).mean()), 4) if tot is not None else None,
        }
    return out


def load_board():
    try:
        b = json.loads(config.BOARD_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, []
    return {(g["home"], g["away"]): g["id"] for g in b.get("games", [])}, b.get("props", [])


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("season", nargs="?", type=int)
    ap.add_argument("week", nargs="?", type=int)
    ap.add_argument("--sims", type=int, default=5000)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--refit", action="store_true")
    args = ap.parse_args()
    t0 = time.time()
    asof = (args.season, args.week) if args.week else matchups.current_week()
    print(f"Week {asof[1]}, {asof[0]}")

    prm = P.load(PARAMS_PKL) if PARAMS_PKL.exists() and not args.refit else None
    if prm is None or tuple(prm.get("asof", ())) != tuple(asof):
        print("Fitting parameters from play-by-play (as of this week)...")
        prm = fit_week(asof)
        P.save(prm, PARAMS_PKL)

    act = data.load_activity(asof[0] - 2)
    pl = data.load_players()
    pm = data.position_map(pl)
    names = dict(zip(pl.gsis_id, pl.display_name))
    games = matchups.build_games(prm, asof, act, pm, names, matchups.live_roster())
    if not games:
        print("No unplayed games this week.")
        return
    for g in games:
        g.names = {**g.sides[0].names, **g.sides[1].names}
    print(f"{len(games)} games x {args.sims:,} sims on {args.workers} workers...")
    base = asof[0] * 100 + asof[1]
    t1 = time.time()
    results = simulate(games, args.sims, args.workers, base)
    print(f"  simulated in {time.time() - t1:.0f}s")

    board_ids, props = load_board()
    sched = props_source.schedule()
    sched = sched.set_index("game_id")
    out_games = []
    for gi, (g, (sc, st)) in enumerate(zip(games, results)):
        gid = g.meta["game_id"]
        r = sched.loc[gid] if gid in sched.index else None
        market = None if r is None else {
            "spread": None if r.spread_line != r.spread_line else float(r.spread_line),
            "total": None if r.total_line != r.total_line else float(r.total_line),
            "ml_home": None if r.home_moneyline != r.home_moneyline else float(r.home_moneyline),
            "ml_away": None if r.away_moneyline != r.away_moneyline else float(r.away_moneyline)}
        bid = board_ids.get((g.meta["home"], g.meta["away"]), gid)
        gp = [p for p in props if p.get("game") == bid]
        out_games.append(summarize(g, sc, st, base, gi, gp, market, bid))
        s = out_games[-1]
        print(f"  {s['away']:>3} @ {s['home']:<3}  {s['home']} {s['win']['home']:.0%}  "
              f"median {s['score']['away']['q'][2]:.0f}-{s['score']['home']['q'][2]:.0f}  "
              f"typical {s['typical']['away']}-{s['typical']['home']}")
    out = {"meta": {"season": asof[0], "week": asof[1], "sims": args.sims,
                    "generated": datetime.now(config.ET).strftime("%Y-%m-%d %I:%M %p ET"),
                    "box": BOX},
           "games": out_games}
    tmp = OUT_JSON.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    tmp.replace(OUT_JSON)
    print(f"Wrote {OUT_JSON.name} ({OUT_JSON.stat().st_size / 1e6:.1f} MB) in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
