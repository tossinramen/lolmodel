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
from . import margin as MG
from . import parlay as PL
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


PTS_PER_FORM = 18.0       # a side's points per unit of offence form (measured on the engine)


def _calib(task):
    """Shift each offence until the sims' average score matches the target."""
    gi, th, ta, n, iters, base = task
    g = _GAMES[gi]
    for it in range(iters):
        h = a = 0.0
        for k in range(n):
            sc, _ = g.run(random.Random(seed_of(base + 777 + it, gi, k)))
            h += sc[0]
            a += sc[1]
        g.adj[0] += (th - h / n) / PTS_PER_FORM
        g.adj[1] += (ta - a / n) / PTS_PER_FORM
    return gi, list(g.adj)


def anchor(games, markets, workers, base, n=400, iters=3, overrides=None):
    """Anchor each game to the market: offence shifts so the sims' average
    score matches the spread and total ((total +/- spread) / 2 a side). The
    sims then spread a market-shaped game across the players - game script
    (who is chasing, who is running out the clock) follows the line."""
    tasks = []
    for gi, (g, mk) in enumerate(zip(games, markets)):
        if mk and mk.get("spread") is not None and mk.get("total") is not None:
            th = (mk["total"] + mk["spread"]) / 2
            tasks.append((gi, th, mk["total"] - th, n, iters, base))
    if not tasks:
        return
    blob = pickle.dumps(games)
    with ProcessPoolExecutor(max_workers=workers, initializer=_init, initargs=(blob, overrides)) as ex:
        for gi, adj in ex.map(_calib, tasks):
            games[gi].adj = adj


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


def proj_of(x, cat):
    """The single best guess for a player's stat line: the median. On the
    2025-26 backtest it missed by slightly less than the average on yardage
    (skewed by long plays) and the same on counts; it is also the 50/50 line."""
    return float(np.median(x))


def active_rows(stats, pi, min_rows=100):
    """The sims a player was in uniform for. Books void a prop when the player
    doesn't play, so his own lines come from these; his absences still shape
    his teammates' (they inherit his volume in the other sims)."""
    act = stats[:, pi * engine.NSTAT + engine.ACT] == 1
    return stats[act] if act.sum() >= min_rows else stats


def stat_col(stats, pi, cat):
    cols = [pi * engine.NSTAT + c for c in CATS[cat]]
    return stats[:, cols].sum(axis=1).astype(np.int32)


def american_to_prob(ml):
    if ml is None or ml != ml:
        return None
    return 100 / (ml + 100) if ml > 0 else -ml / (-ml + 100)


def american_to_decimal(ml):
    if ml is None or ml != ml:
        return None
    return 1 + (ml / 100 if ml > 0 else 100 / -ml)


def market_of(r):
    """Lines and prices for one schedule row (nflverse/nfldata, closing for past games)."""
    if r is None:
        return None
    f = lambda v: None if v != v or v is None else float(v)
    return {"spread": f(r.spread_line), "total": f(r.total_line),
            "ml_home": f(r.home_moneyline), "ml_away": f(r.away_moneyline),
            "sp_home_odds": f(r.home_spread_odds), "sp_away_odds": f(r.away_spread_odds),
            "over_odds": f(r.over_odds), "under_odds": f(r.under_odds)}


def bet_options(h, a, mk, home, away):
    """Every side of ML, spread and total with the sim's win/push chances and
    the expected return per 1 staked at the posted price (a push returns the
    stake). `spread` is nflverse's: positive = home favoured by that much."""
    margin, total = h - a, h + a
    out = []

    def add(kind, side, label, win, push, odds):
        dec = american_to_decimal(odds)
        p, q = float(win.mean()), float(push.mean())
        out.append({"type": kind, "side": side, "label": label, "p": round(p, 4), "push": round(q, 4),
                    "odds": odds, "ev": round(p * dec + q - 1, 4) if dec else None,
                    "fair": round((1 - q) / p, 2) if p > 0 else None})
    if mk.get("ml_home") is not None:
        add("ml", "home", f"{home} ML", margin > 0, margin == 0, mk["ml_home"])
        add("ml", "away", f"{away} ML", margin < 0, margin == 0, mk["ml_away"])
    sp = mk.get("spread")
    if sp is not None:
        hl = -sp
        add("spread", "home", f"{home} {hl:+g}", margin > sp, margin == sp, mk.get("sp_home_odds") or -110)
        add("spread", "away", f"{away} {-hl:+g}", margin < sp, margin == sp, mk.get("sp_away_odds") or -110)
    tot = mk.get("total")
    if tot is not None:
        add("total", "over", f"Over {tot:g}", total > tot, total == tot, mk.get("over_odds") or -110)
        add("total", "under", f"Under {tot:g}", total < tot, total == tot, mk.get("under_odds") or -110)
    return out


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


def attach_pick(s, row):
    """The game's spread pick (and ML lean) from the margin model's projection
    (nflsim.margin), graded when the game has an actual result. The projected
    score splits the projected margin around the sims' total."""
    m = s.get("market") or {}
    if row is None or row.proj != row.proj:
        s["pick"], s["proj"] = None, None
        return s
    proj = float(row.proj)
    total = s["score"]["total"]["m"]
    s["proj"] = {"margin": round(proj, 1), "raw": round(float(row.pred), 1),
                 "home": round((total + proj) / 2, 1), "away": round((total - proj) / 2, 1)}
    pick = MG.spread_pick(s["home"], s["away"], proj, m.get("spread"))
    lean = MG.ml_lean(pick, m.get("ml_home"), m.get("ml_away"))
    a = s.get("actual")
    if a and pick:
        margin = a["home"] - a["away"]
        pick["result"] = MG.grade_spread(pick, margin, m["spread"])
        if lean:
            lean["result"], lean["units"] = MG.grade_ml(lean, margin)
            lean["units"] = round(lean["units"], 2)
    s["pick"] = {"spread": pick, "ml": lean}
    return s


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
        plays = float((stats[:, pi * engine.NSTAT + engine.ACT] == 1).mean())
        own = active_rows(stats, pi)
        touches = stat_col(own, pi, "att").mean() + stat_col(own, pi, "car").mean() + stat_col(own, pi, "tgt").mean()
        if touches < 0.4 and p not in pprops:
            continue
        line = {}
        for c in SHOW.get(pos, SHOW["WR"]):
            x = stat_col(own, pi, c)
            m = float(x.mean())
            if m < (0.3 if c in ("ptd", "int", "cmp", "att", "car", "rec", "tgt") else 2.0) and c != SHOW[pos][0]:
                continue
            line[c] = {"m": round(m, 1), "q": pct(x), "proj": proj_of(x, c)}
        tds = stat_col(own, pi, "td")
        offers = []
        for pr in pprops.get(p, []):
            if pr["cat"] not in CATS:
                continue
            x = stat_col(own, pi, pr["cat"])
            po = float((x > pr["line"]).mean())
            best = max((b.get("o") or -10_000 for b in pr.get("books", [])), default=None)
            offers.append({"cat": pr["cat"], "line": pr["line"], "over": round(po, 4), "main": bool(pr.get("main")),
                           "med": float(np.median(x)), "best_o": best if best and best > -10_000 else None})
        players.append({"pid": p, "n": g.names.get(p, p), "t": tmap[p], "p": pos, "s": line, "plays": round(plays, 3),
                        "td": round(float((tds >= 1).mean()), 4), "props": offers})
    players.sort(key=lambda r: (r["t"] != home, -(r["s"].get("pyd", {}).get("m", 0) +
                                                  r["s"].get("ryd", {}).get("m", 0) + r["s"].get("reyd", {}).get("m", 0))))

    # team stat lines: the average over the sims, summed across each team's players
    team = {}
    for side in g.sides:
        pis = [g.pidx[p] for p in side.pl if p in g.pidx]
        tot = lambda c: sum(stat_col(stats, pi, c) for pi in pis) if pis else np.zeros(n)
        py, ry = tot("pyd"), tot("ryd")
        team[side.team] = {"pyd": round(float(py.mean()), 1), "ryd": round(float(ry.mean()), 1),
                           "yds": round(float((py + ry).mean()), 1), "att": round(float(tot("att").mean()), 1),
                           "cmp": round(float(tot("cmp").mean()), 1), "car": round(float(tot("car").mean()), 1),
                           "ptd": round(float(tot("ptd").mean()), 2), "rtd": round(float(tot("rtd").mean()), 2),
                           "int": round(float(tot("int").mean()), 2)}

    out = {
        "id": board_id, "game_id": meta["game_id"], "home": home, "away": away, "team": team,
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
        bets = bet_options(h, a, market, home, away)
        priced = [b for b in bets if b["ev"] is not None]
        out["market"] = {
            "spread": sp, "total": tot, **{k: market.get(k) for k in ("ml_home", "ml_away")},
            "win_home": round(mh / (mh + ma), 4) if mh and ma else None,
            "home_cover": round(float((margin > sp).mean()), 4) if sp is not None else None,
            "away_cover": round(float((margin < sp).mean()), 4) if sp is not None else None,
            "push": round(float((margin == sp).mean()), 4) if sp is not None else None,
            "over": round(float((total > tot).mean()), 4) if tot is not None else None,
            "under": round(float((total < tot).mean()), 4) if tot is not None else None,
            "bets": bets,
            "best": max(priced, key=lambda b: b["ev"]) if priced else None,
        }
    return out


def load_board():
    try:
        b = json.loads(config.BOARD_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, []
    return {(g["home"], g["away"]): g["id"] for g in b.get("games", [])}, b.get("props", [])


def board_games():
    try:
        return json.loads(config.BOARD_JSON.read_text(encoding="utf-8")).get("games", [])
    except (OSError, ValueError):
        return []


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
    sched_rows = props_source.schedule().set_index("game_id")
    markets = [market_of(sched_rows.loc[g.meta["game_id"]]) if g.meta["game_id"] in sched_rows.index else None
               for g in games]
    anchor(games, markets, args.workers, base)
    results = simulate(games, args.sims, args.workers, base)
    print(f"  simulated in {time.time() - t1:.0f}s")

    print("Margin model (EPA ratings, as of this week)...")
    upcoming_qb = {(g.meta["game_id"], t): q for g in games for t, q in g.meta["qb"].items() if q}
    proj = MG.projections(upcoming_qb).set_index("game_id")
    board_ids, props = load_board()
    sched = props_source.schedule()
    sched = sched.set_index("game_id")
    out_games, all_legs, game_par = [], [], {}
    for gi, (g, (sc, st)) in enumerate(zip(games, results)):
        gid = g.meta["game_id"]
        r = sched.loc[gid] if gid in sched.index else None
        market = market_of(r)
        bid = board_ids.get((g.meta["home"], g.meta["away"]), gid)
        gp = [p for p in props if p.get("game") == bid]
        s = summarize(g, sc, st, base, gi, gp, market, bid)
        attach_pick(s, proj.loc[gid] if gid in proj.index else None)
        # prop parlays: three players' overs, per book (FanDuel, DraftKings), from this game's sims
        s["parlays"] = {}
        for book in PL.BOOKS:
            offers = [{"pid": p["pid"], "cat": p["cat"], "line": p["line"], "o": b["o"]}
                      for p in gp for b in p.get("books", []) if b.get("b") == book and b.get("o") is not None]
            legs = PL.game_legs(g, st, offers, bid, g.names, book)
            all_legs += legs
            if len({lg["pid"] for lg in legs}) >= 3:
                s["parlays"][book] = PL.game_parlays(legs)
        if s["parlays"]:
            game_par[bid] = s["parlays"]
        out_games.append(s)
        pk = (s.get("pick") or {}).get("spread")
        print(f"  {s['away']:>3} @ {s['home']:<3}  proj {s['away']} {s['proj']['away'] if s['proj'] else '?'}"
              f"-{s['proj']['home'] if s['proj'] else '?'} {s['home']}  pick {pk['label'] + ' (edge ' + str(pk['edge']) + ')' if pk else '-'}")
    slate = PL.slate_parlays(all_legs)
    kickoffs = {gm["id"]: datetime.fromisoformat(gm["tipoff"]) for gm in board_games() if gm.get("tipoff")}
    PL.log_picks(f"{asof[0]}-wk{asof[1]:02d}", game_par, slate, kickoffs)
    out = {"meta": {"season": asof[0], "week": asof[1], "sims": args.sims,
                    "generated": datetime.now(config.ET).strftime("%Y-%m-%d %I:%M %p ET"),
                    "box": BOX, "parlay_bt": PL.backtest_note()},
           "games": out_games, "slate_parlays": slate}
    tmp = OUT_JSON.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    tmp.replace(OUT_JSON)
    print(f"Wrote {OUT_JSON.name} ({OUT_JSON.stat().st_size / 1e6:.1f} MB) in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
