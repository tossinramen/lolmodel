"""Walk-forward backtest: for every week, fit on what was known before it,
simulate its games, and grade the sims against what happened.

    python -m nflsim.backtest                       # 2025 week 1 through the last finished week
    python -m nflsim.backtest --sims 2000 --mode oracle
    python -m nflsim.backtest --form-sd 0.25 --plan-conc 25   # try engine settings (fits are cached)

Modes:
  forecast  rosters and injuries as known that week (the honest test)
  oracle    the players who actually took snaps (isolates the engine from roster guessing)

Grades (nfl/data/backtest/report_<mode>.json, and printed):
  games    win-probability log loss and Brier vs the market's moneyline, margin
           and total errors vs the spread and total, and how often the result
           falls inside the sims' 50% and 80% ranges (should be ~50% / ~80%)
  players  for each stat, how often the real line falls inside the sims' 50%
           and 80% ranges, the bias of the sim mean, and anytime-TD calibration
"""
import argparse
import io
import json
import pickle
import random
import sys
import time

import numpy as np
import pandas as pd
import requests

from nflprops import config
from nflprops import source as props_source

from . import data, engine, matchups, roster
from . import params as P
from .fit import fit_week
from .run import CATS, active_rows, american_to_decimal, anchor, bet_options, market_of, simulate

BT_DIR = config.DATA_DIR / "backtest"
ROSTER_URL = f"{config.NFLVERSE}/weekly_rosters/roster_weekly_{{season}}.parquet"
GRADE_CATS = ["pyd", "ptd", "cmp", "att", "int", "ryd", "car", "rec", "tgt", "reyd"]
WEEKLY_COL = {"pyd": "passing_yards", "ptd": "passing_tds", "cmp": "completions", "att": "attempts",
              "int": "passing_interceptions", "ryd": "rushing_yards", "car": "carries",
              "rec": "receptions", "tgt": "targets", "reyd": "receiving_yards"}


def weekly_roster(season, week):
    """Who was on each team that week (nflverse weekly rosters), shaped like matchups.live_roster()."""
    cache = config.CACHE_DIR / f"roster_weekly_{season}.parquet"
    if cache.exists() and season != config.CURRENT_SEASON:
        df = pd.read_parquet(cache)
    else:
        r = requests.get(ROSTER_URL.format(season=season), timeout=300)
        r.raise_for_status()
        df = pd.read_parquet(io.BytesIO(r.content))
        if season != config.CURRENT_SEASON:
            df.to_parquet(cache)
    wk = df[df.week == week]
    team = wk.team.map(lambda t: config.team_code(t) if isinstance(t, str) else t)
    return pd.DataFrame({"player_id": wk.gsis_id, "team": team, "status": wk.status}).dropna(subset=["player_id"])


def weeks_to_test(start, end):
    sched = props_source.schedule()
    done = sched[sched.result.notna()]
    wk = done[["season", "week"]].drop_duplicates().sort_values(["season", "week"])
    keep = [(int(s), int(w)) for s, w in wk.itertuples(index=False)
            if (s, w) >= start and (end is None or (s, w) <= end)]
    return keep, sched


PARAMS_SUB = ""          # --params-sub: grade fits from data/backtest/<sub>/ (see refit_usage.py)


def params_for(asof):
    path = BT_DIR / PARAMS_SUB / f"params_{asof[0]}_{asof[1]:02d}.pkl"
    if path.exists():
        return P.load(path)
    prm = fit_week(asof)
    P.save(prm, path)
    return prm


def oracle_games(prm, asof, act, pm, names, sched):
    """Games built from the players who actually took offensive snaps, with the QB who took the most."""
    wk = act[(act.season == asof[0]) & (act.week == asof[1])]
    out = []
    for r in sched[(sched.season == asof[0]) & (sched.week == asof[1]) & sched.result.notna()].itertuples():
        sides = []
        for team in (r.home_team, r.away_team):
            t = wk[(wk.game_id == r.game_id) & (wk.team == team)]
            players = []
            for p in t.itertuples():
                pos = pm.get(p.player_id)
                if pos not in ("QB", "RB", "WR", "TE"):
                    continue
                u = prm["usage"].get((p.player_id, team))
                if u is None:
                    other = [v for (q, _), v in prm["usage"].items() if q == p.player_id]
                    u = max(other, key=lambda v: v["w"]) if other else None
                tgt, car = (u["tgt"], u["car"]) if u else roster.DEFAULT_SHARE[pos]
                players.append((p.player_id, pos, tgt, car, u["w"] if u else 0.0))
            qbs = t[t.player_id.map(pm) == "QB"].sort_values("offense_pct", ascending=False)
            qb = qbs.player_id.iloc[0] if len(qbs) else roster.starting_qb(players, prm, team)
            sides.append(engine.build_side(prm, team, players, qb, pm, names))
        g = engine.Game(prm, sides[0], sides[1], playoff=(r.game_type != "REG"))
        g.meta = {"game_id": r.game_id, "home": r.home_team, "away": r.away_team}
        out.append(g)
    return out


def forecast_games(prm, asof, act, pm, names, sched):
    gids = set(sched[(sched.season == asof[0]) & (sched.week == asof[1]) & sched.result.notna()].game_id)
    games = matchups.build_games(prm, asof, act, pm, names, weekly_roster(*asof), unplayed_only=False)
    return [g for g in games if g.meta["game_id"] in gids]


def pit(x, y, u):
    """Randomised PIT of a discrete outcome y against sample x: uniform if calibrated."""
    return float((x < y).mean() + u * (x == y).mean())


def bet_result(b, ah, aa, mk):
    """Profit per 1 staked on one bet option, given the final score."""
    m, t = ah - aa, ah + aa
    if b["type"] == "ml":
        won, push = (m > 0, m == 0) if b["side"] == "home" else (m < 0, m == 0)
    elif b["type"] == "spread":
        sp = mk["spread"]
        won, push = (m > sp, m == sp) if b["side"] == "home" else (m < sp, m == sp)
    else:
        tl = mk["total"]
        won, push = (t > tl, t == tl) if b["side"] == "over" else (t < tl, t == tl)
    return 0.0 if push else (american_to_decimal(b["odds"]) - 1 if won else -1.0), ("P" if push else "W" if won else "L")


SNAPPED = set()          # (game_id, player_id) with offensive snaps - filled in main()
COND = True              # grade each player on the sims he played in (props are void if he sits)


def grade_week(asof, games, results, sched, weekly, rng):
    grows, prows, brows = [], [], []
    s = sched.set_index("game_id")
    for g, (sc, st) in zip(games, results):
        gid = g.meta["game_id"]
        r = s.loc[gid]
        h, a = sc[:, 0].astype(int), sc[:, 1].astype(int)
        ah, aa = int(r.home_score), int(r.away_score)
        margin, total = h - a, h + a
        mh, ma = r.home_moneyline, r.away_moneyline
        ph = (100 / (mh + 100) if mh > 0 else -mh / (-mh + 100)) if mh == mh else np.nan
        pa_ = (100 / (ma + 100) if ma > 0 else -ma / (-ma + 100)) if ma == ma else np.nan
        grows.append({
            "season": asof[0], "week": asof[1], "game_id": gid, "home": g.meta["home"], "away": g.meta["away"],
            "home_score": ah, "away_score": aa,
            "p_home": float((h > a).mean() + 0.5 * (h == a).mean()),
            "mkt_home": ph / (ph + pa_) if ph == ph and pa_ == pa_ else np.nan,
            "sim_margin": float(margin.mean()), "sim_total": float(total.mean()),
            "spread": float(r.spread_line) if r.spread_line == r.spread_line else np.nan,
            "total_line": float(r.total_line) if r.total_line == r.total_line else np.nan,
            "pit_margin": pit(margin, ah - aa, rng.random()), "pit_total": pit(total, ah + aa, rng.random()),
            "pit_home": pit(h, ah, rng.random()), "pit_away": pit(a, aa, rng.random()),
            "p_cover": float((margin > r.spread_line).mean()) if r.spread_line == r.spread_line else np.nan,
            "p_over": float((total > r.total_line).mean()) if r.total_line == r.total_line else np.nan,
            "sim_home": float(h.mean()), "sim_away": float(a.mean()),
            "med_home": float(np.median(h)), "med_away": float(np.median(a)),
            "med_margin": float(np.median(margin)), "med_total": float(np.median(total)),
        })
        mk = market_of(r)
        for b in bet_options(h, a, mk, g.meta["home"], g.meta["away"]):
            if b["ev"] is None:
                continue
            profit, res = bet_result(b, ah, aa, mk)
            brows.append({"season": asof[0], "week": asof[1], "game_id": gid, **b, "profit": profit, "result": res})
        real = weekly[weekly.game_id == gid].set_index("player_id")
        for pid, pi in g.pidx.items():
            in_stats = pid in real.index
            played = in_stats or (gid, pid) in SNAPPED
            row = {"season": asof[0], "week": asof[1], "game_id": gid, "pid": pid, "played": played,
                   "pos": next((sd.pl[pid]["pos"] for sd in g.sides if pid in sd.pl), "WR")}
            own = active_rows(st, pi) if COND else st
            tds = (own[:, pi * engine.NSTAT + engine.RT] + own[:, pi * engine.NSTAT + engine.RECT]).astype(int)
            row["p_td"] = float((tds >= 1).mean())
            if played:
                rr = real.loc[pid] if in_stats else pd.Series(0, index=real.columns)
                if isinstance(rr, pd.DataFrame):
                    rr = rr.iloc[0]
                row["td"] = int((rr.rushing_tds or 0) + (rr.receiving_tds or 0) > 0)
            for c in GRADE_CATS:
                x = own[:, [pi * engine.NSTAT + k for k in CATS[c]]].sum(axis=1).astype(int)
                row[c + "_m"] = float(x.mean())
                row[c + "_med"] = float(np.median(x))
                if played:
                    y = int(round(float(rr[WEEKLY_COL[c]] or 0)))
                    row[c] = y
                    row[c + "_pit"] = pit(x, y, rng.random())
            prows.append(row)
    return grows, prows, brows


def logloss(p, y):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean())


def report(G, Pl):
    out = {"games": {}, "players": {}}
    G = G.copy()
    G["y"] = (G.home_score > G.away_score).astype(float) + 0.5 * (G.home_score == G.away_score)
    m = G.mkt_home.notna()
    gs = out["games"]
    gs["n"] = int(len(G))
    gs["logloss_sim"] = logloss(G.p_home, G.y)
    gs["logloss_market"] = logloss(G.mkt_home[m], G.y[m]) if m.any() else None
    gs["logloss_sim_same_games"] = logloss(G.p_home[m], G.y[m]) if m.any() else None
    gs["brier_sim"] = float(((G.p_home - G.y) ** 2).mean())
    gs["brier_market"] = float(((G.mkt_home[m] - G.y[m]) ** 2).mean()) if m.any() else None
    gs["accuracy_sim"] = float(((G.p_home > 0.5) == (G.y > 0.5)).mean())
    act_m = G.home_score - G.away_score
    act_t = G.home_score + G.away_score
    gs["margin_mae_sim"] = float((G.sim_margin - act_m).abs().mean())
    gs["margin_mae_market"] = float((G.spread - act_m).abs().mean())
    gs["total_mae_sim"] = float((G.sim_total - act_t).abs().mean())
    gs["total_mae_market"] = float((G.total_line - act_t).abs().mean())
    gs["total_bias_sim"] = float((G.sim_total - act_t).mean())
    gs["margin_bias_sim"] = float((G.sim_margin - act_m).mean())
    for k in ("margin", "total", "home", "away"):
        p = G["pit_" + k]
        gs[f"{k}_in_50"] = float(p.between(0.25, 0.75).mean())
        gs[f"{k}_in_80"] = float(p.between(0.10, 0.90).mean())
    gs["ats_record_when_sim_edge"] = None
    e = G.p_cover.notna()
    pick = np.where(G.p_cover[e] > 0.5, act_m[e] > G.spread[e], act_m[e] < G.spread[e])
    push = act_m[e] == G.spread[e]
    strong = (G.p_cover[e] - 0.5).abs() >= 0.05
    gs["ats_all"] = f"{int(pick[~push].sum())}-{int((~pick[~push]).sum())}"
    gs["ats_edge5"] = f"{int(pick[~push & strong].sum())}-{int((~pick[~push & strong]).sum())}"
    bins = [0, 0.3, 0.4, 0.5, 0.6, 0.7, 1.01]
    G["bin"] = pd.cut(G.p_home, bins, right=False)
    gs["calibration"] = [{"bin": str(b), "n": int(len(x)), "sim": round(float(x.p_home.mean()), 3),
                          "actual": round(float(x.y.mean()), 3)} for b, x in G.groupby("bin", observed=True)]

    ps = out["players"]
    played = Pl[Pl.played]
    ps["n_player_games"] = int(len(played))
    ps["phantom_share"] = float((~Pl.played).mean())        # simmed but didn't play
    for c in GRADE_CATS:
        col = c + "_pit"
        rel = played[played[c + "_m"] >= (0.5 if c in ("ptd", "int") else 1.0)]
        rel = rel[rel[col].notna()]
        if rel.empty:
            continue
        p = rel[col]
        ps[c] = {"n": int(len(rel)), "in_50": round(float(p.between(0.25, 0.75).mean()), 3),
                 "in_80": round(float(p.between(0.10, 0.90).mean()), 3),
                 "below_10": round(float((p < 0.10).mean()), 3), "above_90": round(float((p > 0.90).mean()), 3),
                 "bias": round(float((rel[c + "_m"] - rel[c]).mean()), 2),
                 "mae": round(float((rel[c + "_m"] - rel[c]).abs().mean()), 2)}
    t = played[played.td.notna()]
    tb = pd.cut(t.p_td, [0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 1.01], right=False)
    ps["td"] = {"n": int(len(t)), "brier": round(float(((t.p_td - t.td) ** 2).mean()), 4),
                "logloss": round(logloss(t.p_td, t.td), 4),
                "calibration": [{"bin": str(b), "n": int(len(x)), "sim": round(float(x.p_td.mean()), 3),
                                 "actual": round(float(x.td.mean()), 3)} for b, x in t.groupby(tb, observed=True)]}
    return out


def print_report(rep):
    g, p = rep["games"], rep["players"]
    print(f"\nGAMES ({g['n']})")
    print(f"  win prob   log loss  sim {g['logloss_sim']:.4f}   (same games: sim {g['logloss_sim_same_games']:.4f}"
          f" vs market {g['logloss_market']:.4f})")
    print(f"             brier     sim {g['brier_sim']:.4f} vs market {g['brier_market']:.4f}   picks right {g['accuracy_sim']:.1%}")
    print(f"  margin MAE sim {g['margin_mae_sim']:.2f} vs spread {g['margin_mae_market']:.2f}   bias {g['margin_bias_sim']:+.2f}")
    print(f"  total  MAE sim {g['total_mae_sim']:.2f} vs line   {g['total_mae_market']:.2f}   bias {g['total_bias_sim']:+.2f}")
    for k in ("margin", "total", "home", "away"):
        print(f"  {k:<7} inside 50% range {g[k + '_in_50']:.1%}   inside 80% range {g[k + '_in_80']:.1%}")
    print(f"  against the spread: all {g['ats_all']}   sim edge >= 5%: {g['ats_edge5']}")
    print("  calibration  " + "  ".join(f"{c['bin']} n={c['n']} sim {c['sim']:.2f} real {c['actual']:.2f}" for c in g["calibration"]))
    print(f"\nPLAYERS ({p['n_player_games']} player-games; {p['phantom_share']:.1%} of simmed players didn't play)")
    print(f"  {'stat':<6}{'n':>6}{'in 50%':>9}{'in 80%':>9}{'<p10':>7}{'>p90':>7}{'bias':>8}{'MAE':>8}")
    for c in GRADE_CATS:
        if c in p:
            x = p[c]
            print(f"  {c:<6}{x['n']:>6}{x['in_50']:>9.1%}{x['in_80']:>9.1%}{x['below_10']:>7.1%}{x['above_90']:>7.1%}"
                  f"{x['bias']:>+8.2f}{x['mae']:>8.2f}")
    t = p["td"]
    print(f"  anytime TD: n={t['n']} brier {t['brier']:.4f}  " +
          "  ".join(f"{c['bin']} sim {c['sim']:.2f} real {c['actual']:.2f} (n={c['n']})" for c in t["calibration"]))


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--start", nargs=2, type=int, default=[2025, 1])
    ap.add_argument("--end", nargs=2, type=int)
    ap.add_argument("--sims", type=int, default=1000)
    ap.add_argument("--mode", choices=["forecast", "oracle"], default="forecast")
    ap.add_argument("--workers", type=int, default=15)
    ap.add_argument("--form-sd", type=float)
    ap.add_argument("--plan-conc", type=float)
    ap.add_argument("--home-edge", type=float)
    ap.add_argument("--strength", type=float)
    ap.add_argument("--plan-sd", type=float)
    ap.add_argument("--rz-edge", type=float)
    ap.add_argument("--tag", default="")
    ap.add_argument("--params-sub", default="")
    ap.add_argument("--anchor", action="store_true", help="anchor each game to its closing spread and total")
    ap.add_argument("--unconditional", action="store_true", help="grade players on all sims, sat-out ones too")
    args = ap.parse_args()
    BT_DIR.mkdir(parents=True, exist_ok=True)
    global PARAMS_SUB, COND
    PARAMS_SUB = args.params_sub
    COND = not args.unconditional
    overrides = {k: v for k, v in (("FORM_SD", args.form_sd), ("PLAN_CONC", args.plan_conc),
                                   ("STRENGTH", args.strength), ("PLAN_SD", args.plan_sd),
                                   ("RZ_EDGE", args.rz_edge)) if v is not None}
    for k, v in overrides.items():
        setattr(engine, k, v)

    weeks, sched = weeks_to_test(tuple(args.start), tuple(args.end) if args.end else None)
    act = data.load_activity(2023)
    pl = data.load_players()
    pm = data.position_map(pl)
    names = dict(zip(pl.gsis_id, pl.display_name))
    weekly = props_source.weekly_stats()
    SNAPPED.update(zip(act.game_id, act.player_id))
    rng = random.Random(7)
    G, Pl, B = [], [], []
    t0 = time.time()
    for asof in weeks:
        t = time.time()
        prm = params_for(asof)
        build = oracle_games if args.mode == "oracle" else forecast_games
        games = build(prm, asof, act, pm, names, sched)
        if not games:
            continue
        if args.home_edge is not None:
            for g in games:
                g.home_edge = args.home_edge
        if args.anchor:
            si = sched.set_index("game_id")
            anchor(games, [market_of(si.loc[g.meta["game_id"]]) for g in games], args.workers,
                   asof[0] * 100 + asof[1], overrides=overrides)
        res = simulate(games, args.sims, args.workers, asof[0] * 100 + asof[1], overrides)
        gr, pr, br = grade_week(asof, games, res, sched, weekly, rng)
        G += gr
        Pl += pr
        B += br
        print(f"  {asof[0]} wk {asof[1]:>2}: {len(games)} games  ({time.time() - t:.0f}s)", flush=True)
    G, Pl, B = pd.DataFrame(G), pd.DataFrame(Pl), pd.DataFrame(B)
    tag = f"{args.mode}{'_' + args.tag if args.tag else ''}"
    G.to_parquet(BT_DIR / f"games_{tag}.parquet")
    Pl.to_parquet(BT_DIR / f"players_{tag}.parquet")
    B.to_parquet(BT_DIR / f"bets_{tag}.parquet")
    rep = report(G, Pl)
    rep["settings"] = {"mode": args.mode, "sims": args.sims, "weeks": [list(w) for w in weeks],
                       "FORM_SD": engine.FORM_SD, "PLAN_CONC": engine.PLAN_CONC, "STRENGTH": engine.STRENGTH,
                       "HOME_EDGE": args.home_edge if args.home_edge is not None else engine.HOME_EDGE}
    (BT_DIR / f"report_{tag}.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    print_report(rep)
    print(f"\n{len(weeks)} weeks in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
