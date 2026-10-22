"""Walk-forward backtest of the game sim's player lines (and game odds).

Each game is simmed from rates as of its own date (only earlier games), with
the players who dressed (the inactive list is out before tip), anchored to
its closing spread and total, then graded against the real box score: how
often the real line lands inside the sims' 50% / 80% ranges, the median's
miss, and bias, per stat; team box totals (sim vs real); bias by size of
role; and every P/R/A over line's sim chance next to whether it hit (the
input the parlay legs are calibrated on: python -m nbasim.parlay --fit).

    python -m nbasim.backtest                    # 2025-26
    python -m nbasim.backtest --season 2024-25 --sims 400
    python -m nbasim.backtest --every 4 --engine '{"P_BLOCK": 0.2}'   # quick check of an engine setting
"""
import argparse
import json
import os
import random
import sys
import time

import numpy as np
import pandas as pd

from . import data, model
from . import params as PR
from . import sim

GRADE = ["pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "pra"]
LEGS = ["pts", "reb", "ast", "pr", "pa", "ra", "pra"]
TEAM = ["fga", "fgm", "fg3m", "reb", "ast", "tov", "stl", "blk"]


def leg_rows(x, y, key, cat, out):
    """Every integer line k where the sims give 'k or more' a 2-98% chance: (key, cat, k, p, hit)."""
    x = np.sort(x)
    lo, hi = int(np.percentile(x, 2)), int(np.percentile(x, 98)) + 1
    for k in range(max(lo, 1), hi + 1):
        p = 1.0 - np.searchsorted(x, k, side="left") / len(x)
        if 0.02 <= p <= 0.98:
            out.append((key, cat, k, p, y >= k))


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--season", default="2025-26")
    ap.add_argument("--sims", type=int, default=500)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--every", type=int, default=1, help="sim every Nth week only (quick checks)")
    ap.add_argument("--engine", default="", help="JSON of engine constants to override")
    ap.add_argument("--no-anchor", action="store_true")
    ap.add_argument("--tag", default="")
    args = ap.parse_args()
    if args.engine:
        os.environ["NBASIM_ENGINE"] = args.engine      # read by engine.py in every worker
    t0 = time.time()
    i = data.SEASONS.index(args.season)
    seasons = data.SEASONS[max(0, i - 1):i + 1]
    P, T, L = data.player_logs(seasons), data.team_logs(seasons), data.all_lines(seasons)
    G = model.build_games(P, T, L)
    book = PR.PlayerBook(P)
    G = G[G.season == args.season].copy()
    played = P[P.MIN > 0].groupby(["GAME_ID", "TEAM_ABBREVIATION"]).PLAYER_ID.apply(list).to_dict()
    actual = P.drop_duplicates(["GAME_ID", "PLAYER_ID"]).set_index(["GAME_ID", "PLAYER_ID"])
    team_act = T.drop_duplicates(["GAME_ID", "TEAM_ABBREVIATION"]).set_index(["GAME_ID", "TEAM_ABBREVIATION"])
    G["wk"] = pd.to_datetime(G.date).dt.to_period("W").astype(str)
    rng = random.Random(7)
    prow, grow, trow, legs = [], [], [], []
    for n_wk, (wk, gw) in enumerate(G.groupby("wk", sort=True)):
        if n_wk % args.every:
            continue
        games, metas, markets = [], [], []
        for r in gw.itertuples():
            ros = {r.home: played.get((r.game_id, r.home), []), r.away: played.get((r.game_id, r.away), [])}
            g = sim.build_game(book, T, r.date, r.home, r.away, ros, neutral=r.neutral)
            games.append(g)
            metas.append(r)
            mk = None if args.no_anchor or pd.isna(r.home_line) or pd.isna(r.total) else \
                {"spread": -float(r.home_line), "total": float(r.total)}
            markets.append(mk)
        base = int(pd.Timestamp(gw.date.min()).strftime("%Y%m%d"))
        sim.anchor(games, markets, args.workers, base)
        res = sim.simulate(games, args.sims, args.workers, base)
        for g, r, (sc, st) in zip(games, metas, res):
            h, a = sc[:, 0].astype(int), sc[:, 1].astype(int)
            grow.append({"game_id": r.game_id, "date": r.date, "home": r.home, "away": r.away,
                         "sim_margin": float((h - a).mean()), "sim_total": float((h + a).mean()),
                         "p_home": float((h > a).mean()), "margin": r.margin, "total_pts": r.home_pts + r.away_pts,
                         "home_line": r.home_line, "total": r.total,
                         "pit_margin": sim.pit(h - a, r.margin, rng.random()),
                         "pit_total": sim.pit(h + a, r.home_pts + r.away_pts, rng.random())})
            for side in g.sides:
                if (r.game_id, side.team) not in team_act.index:
                    continue
                ya = team_act.loc[(r.game_id, side.team)]
                row = {"game_id": r.game_id, "team": side.team}
                for c in TEAM:
                    tot = sum(sim.col(st, g.pidx[p["pid"]], c) for p in side.players)
                    row["s_" + c] = float(np.mean(tot))
                    row["a_" + c] = float(ya[c.upper()])
                trow.append(row)
            for pid, pi in g.pidx.items():
                if (r.game_id, pid) not in actual.index:
                    continue
                y = actual.loc[(r.game_id, pid)]
                own = sim.own_rows(st, pi)
                mins = own[:, pi * sim.E.NSTAT + sim.E.MIN]
                row = {"game_id": r.game_id, "date": r.date, "pid": pid, "min_m": float(mins.mean()),
                       "min_act": float(y.MIN)}
                vals = {"pts": y.PTS, "reb": y.REB, "ast": y.AST, "fg3m": y.FG3M, "stl": y.STL, "blk": y.BLK,
                        "tov": y.TOV, "pra": y.PTS + y.REB + y.AST, "pr": y.PTS + y.REB, "pa": y.PTS + y.AST,
                        "ra": y.REB + y.AST}
                for c in GRADE:
                    x = sim.col(own, pi, c)
                    row[c] = float(vals[c])
                    row[c + "_m"] = float(x.mean())
                    row[c + "_med"] = float(np.median(x))
                    row[c + "_pit"] = sim.pit(x, vals[c], rng.random())
                prow.append(row)
                for c in LEGS:
                    leg_rows(sim.col(own, pi, c), vals[c], f"{r.game_id}_{pid}", c, legs)
        print(f"  {wk}: {len(games)} games ({time.time() - t0:.0f}s)", flush=True)
    Pr, Gr, Tr = pd.DataFrame(prow), pd.DataFrame(grow), pd.DataFrame(trow)
    Lg = pd.DataFrame(legs, columns=["key", "cat", "k", "p", "hit"])
    tag = args.season + (f"_{args.tag}" if args.tag else "")
    Pr.to_parquet(data.CACHE / f"bt_players_{tag}.parquet")
    Gr.to_parquet(data.CACHE / f"bt_games_{tag}.parquet")
    Lg.to_parquet(data.CACHE / f"bt_legs_{tag}.parquet")
    print(f"\nGAMES ({len(Gr)})  margin MAE {(Gr.sim_margin - Gr.margin).abs().mean():.2f}  total MAE "
          f"{(Gr.sim_total - Gr.total_pts).abs().mean():.2f}  margin in80 {Gr.pit_margin.between(.1, .9).mean():.1%}  "
          f"total in80 {Gr.pit_total.between(.1, .9).mean():.1%}")
    print("TEAM BOX (per team-game)  " + "  ".join(f"{c} {Tr['s_' + c].mean():.1f}/{Tr['a_' + c].mean():.1f}" for c in TEAM)
          + "   (sim/real)")
    print(f"PLAYERS ({len(Pr)} player-games)\n  {'stat':<6}{'in50':>7}{'in80':>7}{'<p10':>7}{'>p90':>7}{'MAE med':>9}{'bias':>8}")
    for c in GRADE:
        x = Pr[Pr[c + "_m"] >= (1.0 if c in ('pts', 'reb', 'ast', 'pra', 'fg3m') else 0.3)]
        p = x[c + "_pit"]
        print(f"  {c:<6}{p.between(.25, .75).mean():>7.1%}{p.between(.1, .9).mean():>7.1%}{(p < .1).mean():>7.1%}"
              f"{(p > .9).mean():>7.1%}{(x[c + '_med'] - x[c]).abs().mean():>9.2f}{(x[c + '_m'] - x[c]).mean():>+8.2f}  n={len(x)}")
    print("BIAS BY ROLE (sim mean - real, by sextile of the sim mean)")
    for c in ("min", "pts", "reb", "ast"):
        m, y = (Pr.min_m, Pr.min_act) if c == "min" else (Pr[c + "_m"], Pr[c])
        q = pd.qcut(m, 6, duplicates="drop")
        b = (m - y).groupby(q, observed=True).mean()
        print(f"  {c:<4} " + "  ".join(f"{iv.right:>5.1f}:{v:+.2f}" for iv, v in b.items()))
    print("LEG CALIBRATION ('k or more', sim chance -> how often it happened)")
    bins = [0.02, 0.5, 0.6, 0.7, 0.8, 0.85, 0.9, 0.95, 0.98]
    for c, x in Lg.groupby("cat"):
        b = x.groupby(pd.cut(x.p, bins), observed=True).agg(p=("p", "mean"), hit=("hit", "mean"))
        print(f"  {c:<4} " + "  ".join(f"{r.p:.2f}->{r.hit:.2f}" for r in b.itertuples()))
    print(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
