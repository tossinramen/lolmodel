"""Player props against real sportsbook prices (the NFL twin of nba/nbasim/props_bt.py).

The Odds API history (cd nba && python -m nbasim.odds_api --pull-nfl 2025)
has FanDuel's and DraftKings' yardage / receptions / passing-TD ladders and
anytime-TD prices an hour before kickoff for seven 2025 weeks. Each of those
weeks is simmed from what was known before it (that week's fit, injury
report and roster, anchored to the closing spread and total), and every
line the books offered is graded: calibration, a fitted blend of price and
sims (fit on alternate weeks, scored on the others; refit on all ->
blend.json), whether overs the blend likes pay, and the parlay picker
replayed on real prices.

    python -m nflsim.props_bt            # sims cached in data/props_bt/
"""
import argparse
import json
import re
import sys
import time
import unicodedata

import numpy as np
import pandas as pd

from nflprops import config
from nflprops import source as props_source

from . import data, engine
from . import parlay as PL
from .backtest import forecast_games, params_for, weeks_to_test
from .past import settings
from .run import anchor, market_of, simulate, stat_col

BOOKS = ("fanduel", "draftkings")
CATS = ("pyd", "ryd", "reyd", "rec", "ptd", "td")
OUT = config.DATA_DIR / "props_bt"
PROPS = config.DATA_DIR / "odds_api"


def norm(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[.'’]", "", s).replace("-", " ")
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", s)
    return re.sub(r"\s+", " ", s).strip()


def prices(season):
    D = pd.read_parquet(PROPS / f"props_{season}.parquet")
    D = D[D.book.isin(BOOKS) & D.cat.isin(CATS) & (D.side == "Over")]
    D = D.groupby(["book", "week", "date", "home", "away", "name", "cat", "line"], as_index=False).price.median()
    D["d"] = np.where(D.price > 0, 1 + D.price / 100, 1 + 100 / -D.price)
    D["p_impl"] = 1 / D.d
    return D


# ------------------------------------------------------------------ sims
def sim_weeks(season, weeks, n_sims, workers):
    """{game_id: {"names": {pid: name}, "teams": {pid: team}, pid: {"on": ..., cat: ...}}}, cached per game."""
    OUT.mkdir(parents=True, exist_ok=True)
    key = json.dumps({"settings": settings(), "sims": n_sims}, sort_keys=True, default=str)
    _, sched = weeks_to_test((season, 1), (season, 99))
    act = data.load_activity(season - 2)
    pl = data.load_players()
    pm = data.position_map(pl)
    names = dict(zip(pl.gsis_id, pl.display_name))
    out = {}
    s_idx = sched.set_index("game_id")
    for wk in weeks:
        gids = sched[(sched.season == season) & (sched.week == wk) & sched.result.notna()].game_id.tolist()
        cached = {}
        for gid in gids:
            f = OUT / f"{gid}.json"
            if f.exists():
                z = json.loads(f.read_text())
                if z["key"] == key:
                    cached[gid] = z
        if len(cached) == len(gids):
            for gid, z in cached.items():
                out[gid] = load_game(z, gid)
            continue
        t = time.time()
        asof = (season, wk)
        prm = params_for(asof)
        games = forecast_games(prm, asof, act, pm, names, sched)
        base = asof[0] * 100 + asof[1]
        anchor(games, [market_of(s_idx.loc[g.meta["game_id"]]) for g in games], workers, base)
        res = simulate(games, n_sims, workers, base)
        for g, (sc, st) in zip(games, res):
            gid = g.meta["game_id"]
            team = {pid: s.team for s in g.sides for pid in [s.qb, s.qb2, *s.rec, *s.rush] if pid}
            arrs = {}
            for pid, pi in g.pidx.items():
                arrs[f"{pid}|on"] = st[:, pi * engine.NSTAT + engine.ACT] == 1
                for c in CATS:
                    arrs[f"{pid}|{c}"] = stat_col(st, pi, c).astype(np.int16)
            np.savez_compressed(OUT / f"{gid}.npz", **arrs)
            meta = {"key": key, "names": {p: names.get(p, p) for p in g.pidx}, "teams": team}
            (OUT / f"{gid}.json").write_text(json.dumps(meta))
            out[gid] = load_game(meta, gid)
        print(f"  simmed {season} week {wk}: {len(games)} games ({time.time() - t:.0f}s)", flush=True)
    return out


def load_game(meta, gid):
    z = np.load(OUT / f"{gid}.npz")
    g = {"names": meta["names"], "teams": meta["teams"]}
    for k in z.files:
        pid, what = k.split("|")
        g.setdefault(pid, {})[what] = z[k]
    return g


# ------------------------------------------------------------------ legs
def leg_table(D, S, sched, season):
    """Every priced over with the sims' chance and whether it hit (void if he didn't take a snap)."""
    weekly = props_source.weekly_stats()
    weekly = weekly[weekly.season == season]
    act = data.load_activity(season)
    snapped = set(zip(act.game_id, act.player_id))
    games = sched[sched.season == season]
    gid_of = {(r.gameday, r.home_team, r.away_team): r.game_id for r in games.itertuples()}
    stat = {}
    for r in weekly.itertuples():
        stat[(r.game_id, r.player_id)] = {
            "pyd": r.passing_yards or 0, "ryd": r.rushing_yards or 0, "reyd": r.receiving_yards or 0,
            "rec": r.receptions or 0, "ptd": r.passing_tds or 0, "td": (r.rushing_tds or 0) + (r.receiving_tds or 0)}
    rows, unmatched = [], {}
    D = D.assign(game_id=[gid_of.get(k) for k in zip(D.date, D.home, D.away)])
    for (gid, name, cat), x in D[D.game_id.notna()].groupby(["game_id", "name", "cat"]):
        g = S.get(gid)
        if g is None:
            continue
        by_name = {norm(n): p for p, n in g["names"].items()}
        pid = by_name.get(norm(name))
        if pid is None or pid not in g:
            unmatched[name] = unmatched.get(name, 0) + 1
            continue
        if (gid, pid) not in snapped:
            continue                                   # didn't play: the book voids it
        y = float(stat.get((gid, pid), {}).get(cat, 0) or 0)
        on = g[pid]["on"]
        v = np.sort(g[pid][cat][on]) if on.sum() >= 100 else np.sort(g[pid][cat])
        p_over = 1 - np.searchsorted(v, x.line.to_numpy(), side="right") / len(v)
        rows.append(x.assign(pid=pid, team=g["teams"].get(pid, ""), p_sim=p_over, p_cal=p_over,
                             hit=(y > x.line.to_numpy()).astype(float), actual=y, play=float(on.mean())))
    return pd.concat(rows, ignore_index=True), unmatched


# ------------------------------------------------------------------ fit + replay (as in the NBA version)
def lg(p):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return np.log(p / (1 - p))


def logit_fit(X, y, l2=1e-4):
    X1 = np.c_[np.ones(len(X)), X]
    w = np.zeros(X1.shape[1])
    for _ in range(60):
        p = 1 / (1 + np.exp(-(X1 @ w)))
        g = X1.T @ (y - p) - l2 * w
        H = (X1 * (p * (1 - p))[:, None]).T @ X1 + l2 * np.eye(len(w))
        step = np.linalg.solve(H, g)
        w += step
        if np.abs(step).max() < 1e-9:
            break
    return w


def predict(w, X):
    return 1 / (1 + np.exp(-(np.c_[np.ones(len(X)), X] @ w)))


def scores(p, y):
    p = np.clip(p, 1e-4, 1 - 1e-4)
    return {"logloss": float(-(y * np.log(p) + (1 - y) * np.log(1 - p)).mean()), "brier": float(((p - y) ** 2).mean())}


MODELS = {"price": ["l_impl"], "sims": ["l_cal"], "blend": ["l_impl", "l_cal"]}


def crossfit(L):
    weeks = sorted(L.week.unique())
    fold = {w: i % 2 for i, w in enumerate(weeks)}
    L = L.assign(fold=L.week.map(fold), l_impl=lg(L.p_impl), l_cal=lg(L.p_cal))
    for name, cols in MODELS.items():
        L[f"p_{name}"] = np.nan
        for book in BOOKS:
            for f in (0, 1):
                tr = (L.book == book) & (L.fold != f)
                te = (L.book == book) & (L.fold == f)
                w = logit_fit(L.loc[tr, cols].to_numpy(), L.loc[tr, "hit"].to_numpy())
                L.loc[te, f"p_{name}"] = predict(w, L.loc[te, cols].to_numpy())
    return L


def replay(L, S, prob, book):
    x = L[(L.book == book) & (L.play >= PL.MIN_PLAY) & L.d.between(*PL.LEG_ODDS)]
    out, by_week = [], {}
    for gid, xg in x.groupby("game_id"):
        legs = []
        for r in xg.itertuples():
            arr = S[gid][r.pid]
            legs.append({"gid": gid, "pid": r.pid, "n": r.name, "t": r.team, "cat": r.cat, "line": r.line,
                         "o": int(round(r.price)), "d": r.d, "p_sim": r.p_sim, "p_fd": r.p_impl, "p": getattr(r, prob),
                         "hit": r.hit, "_hit": (arr[r.cat] > r.line) & arr["on"], "_on": arr["on"]})
        by_week.setdefault(xg.week.iloc[0], []).extend(legs)
        pruned = PL.prune(legs)
        for kind, w in PL.WINDOWS.items():
            par = PL.choose(pruned, w, same_game=True)
            if par:
                out.append(grade_par(par, legs, "game", kind, xg.week.iloc[0]))
    for wk, legs in by_week.items():
        pars = PL.slate_parlays(legs, by_book=False) or {}
        for kind, par in pars.items():
            if par:
                out.append(grade_par(par, legs, "week", kind, wk))
    return pd.DataFrame(out)


def grade_par(par, legs, scope, kind, wk):
    hit = {(q["gid"], q["pid"], q["cat"], q["line"]): q["hit"] for q in legs}
    won = all(hit[(q["gid"], q["pid"], q["cat"], q["line"])] == 1 for q in par["legs"])
    return {"scope": scope, "kind": kind, "week": wk, "p": par["p"], "p_book": par["p_fd"], "d": par["d"], "won": won,
            "legs": " | ".join(f"{q['n']} {q['line'] + 0.5:g}+ {q['cat']} ({q['o']:+d})" for q in par["legs"])}


def summarize_parlays(R):
    rows = []
    for (scope, kind), x in R.groupby(["scope", "kind"]):
        units = np.where(x.won, x.d - 1, -1.0)
        rows.append({"scope": scope, "kind": kind, "n": len(x), "won": int(x.won.sum()), "hit": float(x.won.mean()),
                     "expected": float(x.p.mean()), "book_says": float(x.p_book.mean()), "odds": float(x.d.mean()),
                     "roi": float(units.mean())})
    return rows


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--season", type=int, default=2025)
    ap.add_argument("--sims", type=int, default=5000)
    ap.add_argument("--workers", type=int, default=15)
    args = ap.parse_args()
    t0 = time.time()
    D = prices(args.season)
    weeks = [int(w) for w in sorted(D.week.unique())]
    S = sim_weeks(args.season, weeks, args.sims, args.workers)
    _, sched = weeks_to_test((args.season, 1), (args.season, 99))
    L, unmatched = leg_table(D, S, sched, args.season)
    print(f"{len(L):,} graded overs on {L.game_id.nunique()} games ({time.time() - t0:.0f}s); "
          f"unmatched names: {sorted(unmatched.items(), key=lambda t: -t[1])[:10]}")
    L = crossfit(L)
    rep = {"season": args.season, "games": int(L.game_id.nunique()), "lines": int(len(L))}

    print("\nOUT-OF-SAMPLE SCORE (lower is better; folds by week)")
    rep["scores"] = {}
    for book in BOOKS:
        x = L[L.book == book]
        s = {name: scores(x[f"p_{name}"].to_numpy(), x.hit.to_numpy()) for name in MODELS}
        s["raw price"] = scores(x.p_impl.to_numpy(), x.hit.to_numpy())
        s["raw sims"] = scores(x.p_sim.to_numpy(), x.hit.to_numpy())
        rep["scores"][book] = s
        print(f"  {book:<10} " + "  ".join(f"{k} {v['logloss']:.4f}/{v['brier']:.4f}" for k, v in s.items()))
    for cat, x in L[L.book == "fanduel"].groupby("cat"):
        s = {name: scores(x[f"p_{name}"].to_numpy(), x.hit.to_numpy())["logloss"] for name in MODELS}
        print(f"    fanduel {cat:<5} n={len(x):>5}  " + "  ".join(f"{k} {v:.4f}" for k, v in s.items()))

    print("\nCALIBRATION (chance given -> how often it hit)")
    bins = [0, .3, .5, .6, .7, .8, .85, .9, .95, 1]
    rep["calibration"] = {}
    for col in ("p_impl", "p_sim", "p_price", "p_blend"):
        b = L.groupby(pd.cut(L[col], bins), observed=True).agg(p=(col, "mean"), hit=("hit", "mean"), n=("hit", "size"))
        rep["calibration"][col] = [{"p": round(r.p, 3), "hit": round(r.hit, 3), "n": int(r.n)} for r in b.itertuples()]
        print(f"  {col:<8} " + "  ".join(f"{r.p:.2f}->{r.hit:.2f}" for r in b.itertuples()))

    print("\nVALUE: overs the model rates above the price (flat 1 unit each, out of sample)")
    rep["value"] = {}
    for book in BOOKS:
        x = L[L.book == book]
        for name in ("price", "sims", "blend"):
            ev = x[f"p_{name}"] * x.d - 1
            for th in (0.0, 0.05, 0.10):
                sel = x[ev > th]
                if len(sel) < 30:
                    continue
                roi = float(np.where(sel.hit == 1, sel.d - 1, -1).mean())
                rep["value"][f"{book}_{name}_{th}"] = {"n": int(len(sel)), "hit": float(sel.hit.mean()), "roi": roi}
                print(f"  {book:<10} {name:<6} EV>{th:.0%}: {len(sel):>6} bets  hit {sel.hit.mean():.1%}  ROI {roi:+.1%}")
        print(f"  {book:<10} every over: {len(x)} bets  ROI {float(np.where(x.hit == 1, x.d - 1, -1).mean()):+.1%}")

    print("\nPARLAYS REPLAYED ON REAL PRICES (same-game ROI uses the legs' prices multiplied)")
    rep["parlays"] = {}
    for book in BOOKS:
        for prob in ("p_blend", "p_price", "p_sims"):
            R = replay(L, S, prob, book)
            if R.empty:
                continue
            rows = summarize_parlays(R)
            rep["parlays"][f"{book}_{prob}"] = rows
            for r in rows:
                print(f"  {book:<10} {prob:<8} {r['scope']:<5} {r['kind']:<4} n={r['n']:>3}  won {r['won']:>3} "
                      f"({r['hit']:.0%}; expected {r['expected']:.0%}, book {r['book_says']:.0%})  avg odds {r['odds']:.2f}  ROI {r['roi']:+.1%}")
            if prob == "p_blend":
                R.to_csv(OUT / f"parlays_{book}.csv", index=False)

    blend = {}
    for book in BOOKS:
        x = L[L.book == book]
        w = logit_fit(x[MODELS["blend"]].to_numpy(), x.hit.to_numpy())
        blend[book] = {"a": round(float(w[0]), 4), "b_price": round(float(w[1]), 4), "b_sims": round(float(w[2]), 4),
                       "n": int(len(x)), "season": args.season}
    blend["backtest"] = {}
    for code, book, label in (("FD", "fanduel", "FanDuel"), ("DK", "draftkings", "DraftKings")):
        bt = {"book": label, "season": args.season, "games": rep["games"]}
        for r in rep["parlays"].get(f"{book}_p_blend", []):
            scope = "slate" if r["scope"] == "week" else "game"
            bt[f"{scope}_{r['kind']}"] = {k: r[k] for k in ("n", "won", "hit", "expected", "roi")}
        bt["note"] = (f"Same-game returns use the three prices multiplied; {label}'s own same-game price is usually "
                      "lower, so the real return is a little worse.")
        blend["backtest"][code] = bt
    PL.BLEND_PATH.write_text(json.dumps(blend, indent=1))
    rep["blend"] = blend
    print(f"\nblend.json: {blend}")
    (OUT / "report.json").write_text(json.dumps(rep, indent=1, default=float))
    L.drop(columns=["l_impl", "l_cal"]).to_parquet(OUT / "legs.parquet")
    print(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
