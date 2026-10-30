"""Past sims: every game of 2025-26 and this season so far, simmed 5,000 times
from only what was known before tip-off, next to what happened.

    python -m nbasim.past              # adds new weeks (first run ~15 minutes)
    python -m nbasim.past --rebuild

Writes lol-site/public/nba_past.json (index: picks, records, weeks) and one
file per week under lol-site/public/nba_past/ (games, fetched on demand).
Also prints how well the player lines held up (the props backtest).
"""
import argparse
import json
import os
import random
import sys
import time
from datetime import datetime

import numpy as np
import pandas as pd

from nbaprops import config

from . import data, engine as E, model as M
from . import params as PR
from . import run as RN
from . import sim

OUT_JSON = config.ROOT.parent / "lol-site" / "public" / "nba_past.json"
OUT_DIR = config.ROOT.parent / "lol-site" / "public" / "nba_past"
CACHE_DIR = data.CACHE / "past"
SEASONS = ["2025-26", data.CURRENT]
GRADE = ["pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "pra"]


def _old_index():
    """The previous index (to carry its props check forward), decrypting it if sealed."""
    if not OUT_JSON.exists():
        return {}
    j = json.loads(OUT_JSON.read_text(encoding="utf-8"))
    if j.get("sealed"):
        from .seal import unseal
        j = unseal(j)
    return j


def settings():
    """What the cached sims depend on (the spread model's picks are recomputed every run)."""
    return {"engine": [E.MIN_SD, E.PACE_SD, E.FORM_SD, E.BLOWOUT, E.BLOWOUT_STARTER, E.ROTATION,
                       E.AST_2, E.AST_3, E.P_STEAL, E.P_BLOCK, E.P_TEAM_REB, E.P_EXIT, list(PR.MIN_PULL)], "v": 3}   # lists: the cached key comes back from JSON


def week_of(d):
    t = pd.Timestamp(d)
    return (t - pd.Timedelta(days=t.weekday())).strftime("%Y-%m-%d")


def actual_box(P, gid):
    rows = P[(P.GAME_ID == gid) & (P.MIN > 0)].sort_values("MIN", ascending=False)
    box, team, lines = {}, {}, {}
    for t, x in rows.groupby("TEAM_ABBREVIATION"):
        box[t] = [{"pid": str(r.PLAYER_ID), "n": r.PLAYER_NAME, "min": int(round(r.MIN)), "pts": int(r.PTS), "reb": int(r.REB),
                   "ast": int(r.AST), "fg3m": int(r.FG3M), "stl": int(r.STL), "blk": int(r.BLK), "tov": int(r.TOV)}
                  for r in x.itertuples()]
        team[t] = {c: int(x[c.upper() if c != "fg3m" else "FG3M"].sum()) for c in ("fgm", "fga", "fg3m", "reb", "ast", "tov", "stl", "blk")}
        for r in x.itertuples():
            lines[str(r.PLAYER_ID)] = {"pts": int(r.PTS), "reb": int(r.REB), "ast": int(r.AST), "fg3m": int(r.FG3M),
                                       "stl": int(r.STL), "blk": int(r.BLK), "tov": int(r.TOV),
                                       "pra": int(r.PTS + r.REB + r.AST), "min": int(round(r.MIN))}
    return box, team, lines


def build_week(wk, gw, P, T, book, names, sims, workers, rng, grades):
    played = P[P.MIN > 0].groupby(["GAME_ID", "TEAM_ABBREVIATION"]).PLAYER_ID.apply(list).to_dict()
    games, metas, markets = [], [], []
    for r in gw.itertuples():
        ros = {r.home: played.get((r.game_id, r.home), []), r.away: played.get((r.game_id, r.away), [])}
        games.append(sim.build_game(book, T, r.date, r.home, r.away, ros, neutral=r.neutral))
        metas.append({"id": r.game_id, "game_id": r.game_id, "date": r.date, "home": r.home, "away": r.away})
        markets.append(None if pd.isna(r.home_line) or pd.isna(r.total) else
                       {"spread": -float(r.home_line), "total": float(r.total), "ml_home": r.ml_home, "ml_away": r.ml_away,
                        "book": None})
    base = int(pd.Timestamp(wk).strftime("%Y%m%d"))
    sim.anchor(games, markets, workers, base)
    res = sim.simulate(games, sims, workers, base)
    out = []
    for g, meta, mk, r, (sc, st) in zip(games, metas, markets, gw.itertuples(), res):
        s = RN.summarize(g, sc, st, meta, [], mk, names, {})
        box, team, lines = actual_box(P, r.game_id)
        s["actual"] = {"home": int(r.home_pts), "away": int(r.away_pts)}
        s["actual_box"], s["actual_team"] = box, team
        for p in s["players"]:
            p["act"] = lines.get(p["pid"])
        # props backtest: each player's sims (the ones he played in) vs his real line
        for pid, pi in g.pidx.items():
            y = lines.get(str(pid))
            if not y:
                continue
            own = sim.own_rows(st, pi)
            for c in GRADE:
                x = sim.col(own, pi, c)
                grades.append((c, float(x.mean()), float(np.median(x)), y[c], sim.pit(x, y[c], rng.random())))
        out.append(s)
    return out


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sims", type=int, default=5000)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--rebuild", action="store_true")
    args = ap.parse_args()
    t0 = time.time()
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    seasons = data.SEASONS
    P, T, L = data.player_logs(seasons), data.team_logs(seasons), data.all_lines(seasons)
    G = M.build_games(P, T, L)
    pg = M.player_games(P)
    # the spread model, walk-forward: each game's projection from a fit on earlier games only
    print("Spread model features (cached, new games only)...", flush=True)
    F = M.features_cached(G, pg)
    D = M.walk_forward(F, G)
    proj = dict(zip(D.game_id, D.pred))
    book = PR.PlayerBook(P)
    names = dict(zip(P.PLAYER_ID.astype(str), P.PLAYER_NAME))
    want = {"settings": settings(), "sims": args.sims}
    rng = random.Random(7)
    grades = []
    weeks = []
    done = G[G.season.isin(SEASONS) & G.margin.notna()].copy()
    done["wk"] = done.date.map(week_of)
    for wk, gw in done.groupby("wk", sort=True):
        path = CACHE_DIR / f"{wk}.json"
        cached = json.loads(path.read_text(encoding="utf-8")) if path.exists() and not args.rebuild else None
        fresh = False
        if cached and cached.get("key") == want and len(cached["games"]) == len(gw):
            games = cached["games"]
        else:
            fresh = True
            t = time.time()
            games = build_week(wk, gw, P, T, book, names, args.sims, args.workers, rng, grades)
            path.write_text(json.dumps({"key": want, "games": games}, separators=(",", ":")), encoding="utf-8")
            print(f"  week of {wk}: {len(games)} games ({time.time() - t:.0f}s)", flush=True)
        for s in games:
            pr = proj.get(s["game_id"])
            RN.attach_pick(s, None if pr is None or pr != pr else M.SHRINK * pr, pr if pr == pr else 0.0, s["actual"])
        season = gw.season.iloc[0]
        if fresh or args.rebuild or not (OUT_DIR / f"{wk}.json").exists():   # sealed files churn if rewritten
            (OUT_DIR / f"{wk}.json").write_text(json.dumps({"games": games}, separators=(",", ":")), encoding="utf-8")
        recs = [s["pick"]["spread"]["result"] for s in games if s.get("pick") and s["pick"].get("spread")]
        weeks.append({"week": wk, "season": season, "file": f"nba_past/{wk}.json", "n": len(games),
                      "w": recs.count("W"), "l": recs.count("L"), "p": recs.count("P"), "games": None})
        for s in games:
            s["_season"] = season
        weeks[-1]["_games"] = games
    # pick list + records
    rows = []
    for w in weeks:
        for s in w.pop("_games"):
            sp = (s.get("pick") or {}).get("spread")
            if not sp or not sp.get("result"):
                continue
            rows.append({"date": s["date"], "week": w["week"], "season": s["_season"], "away": s["away"], "home": s["home"],
                         "pick": sp["label"], "edge": sp["edge"], "proj_away": s["proj"]["away"], "proj_home": s["proj"]["home"],
                         "final_away": s["actual"]["away"], "final_home": s["actual"]["home"], "result": sp["result"]})
    rows.sort(key=lambda r: (r["date"], r["home"]), reverse=True)
    rec = lambda xs: {"w": sum(x["result"] == "W" for x in xs), "l": sum(x["result"] == "L" for x in xs),
                      "p": sum(x["result"] == "P" for x in xs)}
    def season_picks(xs):
        return {"spread": rec(xs),
                "by_edge": [{"label": lab, **rec([r for r in xs if lo <= r["edge"] < hi])}
                            for lab, lo, hi in (("under 2", 0, 2), ("2 to 4", 2, 4), ("4 to 7", 4, 7), ("7+", 7, 99))],
                "by_week": [{"week": wk, **rec([r for r in xs if r["week"] == wk])} for wk in sorted({r["week"] for r in xs})],
                "list": xs}
    by_season = {s_: season_picks([r for r in rows if r["season"] == s_]) for s_ in SEASONS
                 if any(r["season"] == s_ for r in rows)}
    cur = [r for r in rows if r["season"] == SEASONS[-1]] or [r for r in rows if r["season"] == SEASONS[0]]
    show_season = cur[0]["season"] if cur else SEASONS[0]
    picks = season_picks(cur)
    long_run = []
    for s_, x in D[D.pred.notna() & D.margin.notna() & D.home_line.notna()].groupby("season"):
        sp = -x.home_line
        cov = x.margin - sp
        win = np.where(M.SHRINK * x.pred > sp, cov > 0, cov < 0)
        push = (cov == 0).to_numpy()
        long_run.append({"season": s_, "spread": {"W": int((win & ~push).sum()), "L": int((~win & ~push).sum()),
                                                  "P": int(push.sum())},
                         "winners": round(float(((x.pred > 0) == (x.margin > 0)).mean()), 4),
                         "market_fav": round(float(((sp > 0) == (x.margin > 0)).mean()), 4)})
    props = {}
    if grades:
        Gd = pd.DataFrame(grades, columns=["cat", "m", "med", "y", "pit"])
        for c, x in Gd.groupby("cat"):
            x = x[x.m >= (1.0 if c in ("pts", "reb", "ast", "pra", "fg3m") else 0.3)]
            props[c] = {"n": int(len(x)), "in80": round(float(x.pit.between(.1, .9).mean()), 3),
                        "in50": round(float(x.pit.between(.25, .75).mean()), 3),
                        "mae": round(float((x.med - x.y).abs().mean()), 2), "bias": round(float((x.m - x.y).mean()), 2)}
        old = _old_index().get("props_check") if OUT_JSON.exists() else None
        props = props or old
    else:
        props = _old_index().get("props_check") if OUT_JSON.exists() else None
    out = {"meta": {"sport": "nba", "season": show_season, "seasons": SEASONS, "sims": args.sims, "unit": "week",
                    "generated": datetime.now(config.ET).strftime("%Y-%m-%d %I:%M %p ET")},
           "picks": picks if cur else None, "picks_by_season": by_season, "long_run": long_run, "props_check": props, "rule": {"shrink": M.SHRINK},
           "weeks": weeks[::-1]}
    OUT_JSON.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    from . import parlay as PL
    for k, r in PL.record(PL.grade(P)).items():              # logged prop parlays, now that games are final
        print(f"  parlays {k:<11} {r['w']}-{r['l']}  (expected {r['expected']:.0%})  units {r['units']:+.2f}")
    from . import top20
    top20.grade(P)                                           # the logged top 20s, likewise
    from .seal import seal_all
    seal_all()                               # readable only with the password (see seal.py)
    sp = picks["spread"]
    print(f"{show_season} spread picks {sp['w']}-{sp['l']}-{sp['p']} ({sp['w'] / max(sp['w'] + sp['l'], 1):.1%})")
    for x in long_run:
        s_ = x["spread"]
        print(f"  {x['season']}: spread {s_['W']}-{s_['L']}-{s_['P']} ({s_['W'] / max(s_['W'] + s_['L'], 1):.1%})  "
              f"winners {x['winners']:.1%} (market favourite {x['market_fav']:.1%})")
    if props:
        for c, v in props.items():
            print(f"  {c:<5} in80 {v['in80']:.1%}  in50 {v['in50']:.1%}  median miss {v['mae']}  bias {v['bias']:+}")
    print(f"Wrote {OUT_JSON.name} + {len(weeks)} week files in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
