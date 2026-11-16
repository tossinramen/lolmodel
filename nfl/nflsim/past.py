"""Past results: this season's finished games from week 2 on, each simulated
5,000 times from only what was known before it (fit as of that week, that
week's injury report and roster), next to what actually happened.

    python -m nflsim.past              # adds any newly finished weeks
    python -m nflsim.past --rebuild    # re-simulate every week (after engine changes)

Writes lol-site/public/nfl_past.json. Each week is cached in nfl/data/past/
and only re-simulated when missing or when the engine settings change.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime

import numpy as np
import pandas as pd

from nflprops import config
from nflprops import source as props_source

from . import data, engine
from .backtest import BT_DIR, bet_result, forecast_games, params_for, weeks_to_test, WEEKLY_COL
from . import margin as MG
from .run import CATS, anchor, attach_pick, market_of, simulate, summarize

PAST_DIR = config.DATA_DIR / "past"
OUT_JSON = config.ROOT.parent / "lol-site" / "public" / "nfl_past.json"
FIRST_WEEK = 2          # every team's 2nd game on: week 1 has no current-season data
ACT_CATS = ["pyd", "ptd", "cmp", "att", "int", "ryd", "car", "rec", "tgt", "reyd"]


def settings():
    return {k: getattr(engine, k) for k in ("STRENGTH", "RZ_EDGE", "PLAN_SD", "CARRY_CONC", "PLAN_CONC",
                                            "FORM_SD", "HOME_EDGE", "CLOCK_SCALE", "QB_EXIT")} | {"avail": 1, "anchor": 1}


def actual_lines(weekly, gid):
    real = weekly[weekly.game_id == gid]
    out = {}
    for r in real.itertuples():
        line = {c: int(round(float(getattr(r, WEEKLY_COL[c]) or 0))) for c in ACT_CATS}
        line["td"] = int((r.rushing_tds or 0) + (r.receiving_tds or 0))
        out[r.player_id] = line
    return out


TEAM_COLS = {"pyd": "passing_yards", "ryd": "rushing_yards", "att": "attempts", "cmp": "completions",
             "car": "carries", "ptd": "passing_tds", "rtd": "rushing_tds", "int": "passing_interceptions",
             "sacks": "sacks_suffered"}


def actual_team(weekly, gid):
    """Each team's real stat line and full skill-player box score, from nflverse weekly stats."""
    real = weekly[(weekly.game_id == gid) & weekly.position_group.isin(["QB", "RB", "WR", "TE"])]
    teams, box = {}, {}
    for team, t in real.groupby("team"):
        line = {k: int(round(float(t[c].fillna(0).sum()))) for k, c in TEAM_COLS.items()}
        line["yds"] = line["pyd"] + line["ryd"]
        line["fum"] = int(t[["sack_fumbles_lost", "rushing_fumbles_lost", "receiving_fumbles_lost"]].fillna(0).sum().sum())
        teams[team] = line
        rows = []
        for r in t.itertuples():
            row = {"pid": r.player_id, "n": r.player_display_name, "p": r.position,
                   **{c: int(round(float(getattr(r, WEEKLY_COL[c]) or 0))) for c in ACT_CATS},
                   "rtd": int(r.rushing_tds or 0), "retd": int(r.receiving_tds or 0)}
            if row["att"] or row["car"] or row["tgt"]:
                rows.append(row)
        rows.sort(key=lambda x: -(x["pyd"] + x["ryd"] + x["reyd"]))
        box[team] = rows
    return teams, box


def grade(s, r, weekly):
    """Attach the real result to one game summary, and how the sim's calls did."""
    ah, aa = int(r.home_score), int(r.away_score)
    s["actual"] = {"home": ah, "away": aa}
    win = s["win"]
    pick = s["home"] if win["home"] >= win["away"] else s["away"]
    winner = s["home"] if ah > aa else s["away"] if aa > ah else None
    s["calls"] = {"pick": pick, "pick_p": round(max(win["home"], win["away"]), 4), "winner": winner,
                  "pick_right": None if winner is None else pick == winner,
                  "margin_err": round(s["score"]["margin"]["m"] - (ah - aa), 1),
                  "total_err": round(s["score"]["total"]["m"] - (ah + aa), 1)}
    s["actual_team"], s["actual_box"] = actual_team(weekly, s["game_id"])
    mk = market_of(r)
    m = s.get("market")
    if m and m.get("spread") is not None:
        # the sim's side against the spread, and on the total: whichever it gives the better chance
        home_p, away_p = m["home_cover"], m["away_cover"]
        side = "home" if home_p >= away_p else "away"
        b = next(x for x in m["bets"] if x["type"] == "spread" and x["side"] == side)
        s["calls"]["ats"] = {"label": b["label"], "p": b["p"], "result": bet_result(b, ah, aa, mk)[1]}
    if m and m.get("total") is not None:
        side = "over" if m["over"] >= m["under"] else "under"
        b = next(x for x in m["bets"] if x["type"] == "total" and x["side"] == side)
        s["calls"]["ou"] = {"label": b["label"], "p": b["p"], "result": bet_result(b, ah, aa, mk)[1]}
    if m:
        for b in m["bets"]:
            if b["ev"] is not None:
                b["profit"], b["result"] = bet_result(b, ah, aa, mk)
        if m.get("best"):
            m["best"] = next(b for b in m["bets"] if b["label"] == m["best"]["label"])
    real = actual_lines(weekly, s["game_id"])
    for p in s["players"]:
        p["act"] = real.get(p["pid"])          # None: simmed but didn't play
    return s


def build_week(asof, sched, act, pm, names, weekly, sims, workers):
    prm = params_for(asof)
    games = forecast_games(prm, asof, act, pm, names, sched)
    for g in games:
        g.names = {**g.sides[0].names, **g.sides[1].names}
    base = asof[0] * 100 + asof[1]
    s_idx0 = sched.set_index("game_id")
    anchor(games, [market_of(s_idx0.loc[g.meta["game_id"]]) for g in games], workers, base)
    res = simulate(games, sims, workers, base)
    s_idx = sched.set_index("game_id")
    out = []
    for gi, (g, (sc, st)) in enumerate(zip(games, res)):
        r = s_idx.loc[g.meta["game_id"]]
        g.meta.update(date=r.gameday, time=r.gametime, out=g.meta.get("out", {}))
        s = summarize(g, sc, st, base, gi, [], market_of(r), g.meta["game_id"])
        out.append(grade(s, r, weekly))
    out.sort(key=lambda s: (s["date"], s["time"] or "", s["game_id"]))
    return out


def summary(games):
    """Season-to-date record of the sim's calls."""
    done = [g for g in games if g["calls"]["winner"] is not None]
    right = sum(g["calls"]["pick_right"] for g in done)
    out = {"games": len(games), "straight_up": f"{right}-{len(done) - right}",
           "margin_mae": round(float(np.mean([abs(g["calls"]["margin_err"]) for g in games])), 2),
           "total_mae": round(float(np.mean([abs(g["calls"]["total_err"]) for g in games])), 2)}
    act = lambda g: g["actual"]["home"] - g["actual"]["away"]
    out["market_margin_mae"] = round(float(np.mean([abs(g["market"]["spread"] - act(g)) for g in games
                                                     if g.get("market") and g["market"]["spread"] is not None])), 2)
    out["market_total_mae"] = round(float(np.mean([abs(g["market"]["total"] - g["actual"]["home"] - g["actual"]["away"])
                                                    for g in games if g.get("market") and g["market"]["total"] is not None])), 2)
    bets = {}
    for g in games:
        m = g.get("market") or {}
        if m.get("best") and "result" in m["best"]:
            for key in ("all", m["best"]["type"]):
                b = bets.setdefault(key, {"w": 0, "l": 0, "p": 0, "units": 0.0, "n": 0})
                b[{"W": "w", "L": "l", "P": "p"}[m["best"]["result"]]] += 1
                b["units"] = round(b["units"] + m["best"]["profit"], 2)
                b["n"] += 1
    out["best_bets"] = bets

    def rec(key, conf=None):
        xs = [g["calls"][key] for g in games if key in g["calls"]
              and (conf is None or g["calls"][key]["p"] >= conf)]
        w = sum(x["result"] == "W" for x in xs)
        l = sum(x["result"] == "L" for x in xs)
        return {"w": w, "l": l, "p": len(xs) - w - l}
    su = lambda lo: [g for g in done if g["calls"]["pick_p"] >= lo]
    out["records"] = {
        "su": {"w": right, "l": len(done) - right, "ties": len(games) - len(done)},
        "su_60": {"w": sum(g["calls"]["pick_right"] for g in su(0.6)), "l": sum(not g["calls"]["pick_right"] for g in su(0.6))},
        "su_70": {"w": sum(g["calls"]["pick_right"] for g in su(0.7)), "l": sum(not g["calls"]["pick_right"] for g in su(0.7))},
        "ats": rec("ats"), "ats_55": rec("ats", 0.55), "ou": rec("ou"), "ou_55": rec("ou", 0.55),
    }
    out["by_week"] = []
    for wk in sorted({g["week"] for g in games}):
        gs = [g for g in games if g["week"] == wk]
        d = [g for g in gs if g["calls"]["winner"] is not None]
        a = [g["calls"]["ats"]["result"] for g in gs if "ats" in g["calls"]]
        o = [g["calls"]["ou"]["result"] for g in gs if "ou" in g["calls"]]
        out["by_week"].append({"week": wk, "su": f"{sum(g['calls']['pick_right'] for g in d)}-{sum(not g['calls']['pick_right'] for g in d)}",
                               "ats": f"{a.count('W')}-{a.count('L')}" + (f"-{a.count('P')}" if a.count("P") else ""),
                               "ou": f"{o.count('W')}-{o.count('L')}" + (f"-{o.count('P')}" if o.count("P") else "")})
    inside = {c: [0, 0] for c in ACT_CATS}
    for g in games:
        for p in g["players"]:
            if not p.get("act"):
                continue
            for c, st in p["s"].items():
                if c in inside and st["m"] >= 1:
                    y = p["act"][c]
                    inside[c][0] += st["q"][0] <= y <= st["q"][4]
                    inside[c][1] += 1
    out["players_in_80"] = {c: round(a / n, 3) for c, (a, n) in inside.items() if n}
    return out


def picks_summary(games):
    """Record of the spread picks (and ML leans), overall, by edge and by week, plus every pick."""
    rows = []
    for g in games:
        p = (g.get("pick") or {}).get("spread")
        if not p or not p.get("result"):
            continue
        lean = (g.get("pick") or {}).get("ml")
        rows.append({"date": g["date"], "week": g["week"], "away": g["away"], "home": g["home"],
                     "pick": p["label"], "edge": p["edge"], "proj_away": g["proj"]["away"], "proj_home": g["proj"]["home"],
                     "final_away": g["actual"]["away"], "final_home": g["actual"]["home"], "result": p["result"],
                     "ml": lean["label"] + f" {lean['odds']:+.0f}" if lean else None,
                     "ml_result": lean.get("result") if lean else None, "ml_units": lean.get("units") if lean else None})
    rows.sort(key=lambda r: (r["date"], r["home"]), reverse=True)

    def rec(xs):
        return {"w": sum(x["result"] == "W" for x in xs), "l": sum(x["result"] == "L" for x in xs),
                "p": sum(x["result"] == "P" for x in xs)}
    edges = [{"label": lab, **rec([r for r in rows if lo <= r["edge"] < hi])}
             for lab, lo, hi in (("under 1.5", 0, 1.5), ("1.5 to 3", 1.5, 3), ("3 to 5", 3, 5), ("5+", 5, 99))]
    weeks = [{"week": w, **rec([r for r in rows if r["week"] == w])} for w in sorted({r["week"] for r in rows})]
    mls = [r for r in rows if r["ml_result"]]
    ml = {"w": sum(r["ml_result"] == "W" for r in mls), "l": sum(r["ml_result"] == "L" for r in mls),
          "p": sum(r["ml_result"] == "P" for r in mls), "units": round(sum(r["ml_units"] for r in mls), 2)}
    return {"spread": rec(rows), "by_edge": edges, "by_week": weeks, "ml": ml, "list": rows}


def backtest_record():
    """The same best-bet rule over the whole 2025-26 backtest, for context."""
    path = BT_DIR / "bets_forecast_v2.parquet"
    if not path.exists():
        return None
    B = pd.read_parquet(path)
    best = B.loc[B.groupby("game_id").ev.idxmax()]
    out = {}
    for key, sl in [("all", best)] + list(best.groupby("type")):
        for thr in (0.0, 0.05):
            x = sl[sl.ev > thr]
            if len(x):
                out[f"{key}_ev{int(thr * 100)}"] = {
                    "n": int(len(x)), "w": int((x.result == "W").sum()), "l": int((x.result == "L").sum()),
                    "p": int((x.result == "P").sum()), "units": round(float(x.profit.sum()), 2),
                    "roi": round(float(x.profit.mean()), 4)}
    out["seasons"] = sorted(B.season.unique().tolist())
    return out


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--season", type=int, default=config.CURRENT_SEASON)
    ap.add_argument("--sims", type=int, default=5000)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--rebuild", action="store_true")
    args = ap.parse_args()
    t0 = time.time()
    PAST_DIR.mkdir(parents=True, exist_ok=True)
    BT_DIR.mkdir(parents=True, exist_ok=True)
    weeks, sched = weeks_to_test((args.season, FIRST_WEEK), (args.season, 99))
    act = data.load_activity(args.season - 2)
    pl = data.load_players()
    pm = data.position_map(pl)
    names = dict(zip(pl.gsis_id, pl.display_name))
    weekly = props_source.weekly_stats()
    want = {"settings": settings(), "sims": args.sims}
    all_weeks = []
    for asof in weeks:
        path = PAST_DIR / f"{asof[0]}_{asof[1]:02d}.json"
        cached = json.loads(path.read_text(encoding="utf-8")) if path.exists() and not args.rebuild else None
        # a week cached after only Thursday's game was final must be rebuilt once the rest finish
        n_done = int(((sched.season == asof[0]) & (sched.week == asof[1]) & sched.result.notna()).sum())
        if cached and cached.get("key") == want and len(cached["games"]) >= n_done:
            games = cached["games"]
        else:
            t = time.time()
            games = build_week(asof, sched, act, pm, names, weekly, args.sims, args.workers)
            path.write_text(json.dumps({"key": want, "games": games}, separators=(",", ":")), encoding="utf-8")
            print(f"  {asof[0]} wk {asof[1]}: {len(games)} games ({time.time() - t:.0f}s)", flush=True)
        for gm in games:
            gm["week"] = asof[1]
        all_weeks.append({"week": asof[1], "games": games})
    from . import parlay as PL
    PL.grade(sched, weekly, set(zip(act.game_id, act.player_id)))   # logged prop parlays, now that games are final
    print("Margin model projections (walk-forward, 2019 on)...")
    D = MG.projections()
    proj = D.set_index("game_id")
    flat = [g for w in all_weeks for g in w["games"]]
    for g in flat:
        attach_pick(g, proj.loc[g["game_id"]] if g["game_id"] in proj.index else None)
    out = {"meta": {"season": args.season, "sims": args.sims, "from_week": FIRST_WEEK,
                    "generated": datetime.now(config.ET).strftime("%Y-%m-%d %I:%M %p ET")},
           "summary": summary(flat) if flat else None, "backtest": backtest_record(),
           "picks": picks_summary(flat) if flat else None,
           "long_run": [x for x in MG.long_run(D) if x["season"] < args.season],
           "rule": {"shrink": MG.SHRINK},
           "weeks": all_weeks[::-1]}
    tmp = OUT_JSON.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    tmp.replace(OUT_JSON)
    pk = out["picks"]
    if pk:
        sp, ml = pk["spread"], pk["ml"]
        print(f"{args.season} spread picks {sp['w']}-{sp['l']}-{sp['p']}"
              f" ({sp['w'] / max(sp['w'] + sp['l'], 1):.1%}); ML leans {ml['w']}-{ml['l']} {ml['units']:+.2f}u")
        for x in out["long_run"]:
            s_ = x["spread"]
            print(f"  {x['season']}: spread {s_['W']}-{s_['L']}-{s_['P']} ({s_['W'] / max(s_['W'] + s_['L'], 1):.1%})"
                  f"  ML leans {x['ml']['W']}-{x['ml']['L']} {x['ml']['units']:+.1f}u")
    print(f"Wrote {OUT_JSON.name} ({OUT_JSON.stat().st_size / 1e6:.1f} MB) in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
