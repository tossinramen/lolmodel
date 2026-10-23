"""Player props against real sportsbook prices.

The Odds API history (python -m nbasim.odds_api --pull) has FanDuel's and
DraftKings' points / rebounds / assists / PRA ladders an hour before tip for
a sample of 2025-26 games. Each of those games is simmed from what was known
before it (rates as of the day, the players who dressed, anchored to the
closing spread and total) and every line the books offered is graded:

  calibration  how often legs given X% hit: the sims, the recalibrated sims,
               the book's price, the blend
  blend        hit ~ logit(price) + logit(sims), fit on half the game days and
               scored on the other half; refit on all of them -> blend.json
  value        do overs the blend rates above the price actually pay?
  parlays      the parlay picker replayed on real prices, per game and daily

    python -m nbasim.props_bt            # sims cached in data/sim/props_bt/
"""
import argparse
import json
import sys
import time

import numpy as np
import pandas as pd

from nbaprops.build import norm_name

from . import data, model as M, odds_api, parlay as PL, params as PR, sim
from .past import settings

BOOKS = ("fanduel", "draftkings")
CATS = ("pts", "reb", "ast", "pra")
OUT = data.CACHE / "props_bt"
STARTERS = data.CACHE / "starters.parquet"      # official starting lineups, fetched by parlay_lab


def add_starters(L):
    if not STARTERS.exists():
        return L
    st = pd.read_parquet(STARTERS).drop_duplicates(["game_id", "pid"]).set_index(["game_id", "pid"]).starter
    return L.assign(starter=[st.get((g, int(p))) for g, p in zip(L.game_id, L.pid)])


# ------------------------------------------------------------------ prices + ids
def prices(season):
    D = pd.read_parquet(odds_api.CACHE / f"props_{season}.parquet")
    D = D[D.book.isin(BOOKS) & D.cat.isin(CATS)]
    # one price per book / game / player / stat / side / line (a ladder can repeat the main line)
    D = D.groupby(["book", "date", "home", "away", "name", "cat", "side", "line"], as_index=False).price.median()
    D["d"] = np.where(D.price > 0, 1 + D.price / 100, 1 + 100 / -D.price)
    D["p_impl"] = 1 / D.d
    return D


def attach_ids(D, G, P):
    """game_id from (date, home, away); player id by name among that game's box score (else: he sat)."""
    gid = {(r.date, r.home, r.away): r.game_id for r in G.itertuples()}
    D = D.assign(game_id=[gid.get(k) for k in zip(D.date, D.home, D.away)])
    D = D[D.game_id.notna()].copy()
    box = P[P.GAME_ID.isin(set(D.game_id))]
    by_name, by_last = {}, {}
    for r in box.itertuples():
        k = norm_name(r.PLAYER_NAME)
        by_name[(r.GAME_ID, k)] = r.PLAYER_ID
        parts = k.split(" ")
        by_last.setdefault((r.GAME_ID, parts[-1], parts[0][:1]), []).append(r.PLAYER_ID)
    season_names = {norm_name(n) for n in P.PLAYER_NAME.unique()}
    pids, unknown = [], {}
    for g, n in zip(D.game_id, D.name):
        k = norm_name(n)
        pid = by_name.get((g, k))
        if pid is None:
            parts = k.split(" ")
            c = by_last.get((g, parts[-1], parts[0][:1]), [])
            pid = c[0] if len(c) == 1 else None
        if pid is None and k not in season_names:
            unknown[n] = unknown.get(n, 0) + 1
        pids.append(pid)
    D["pid"] = pids
    return D, unknown


# ------------------------------------------------------------------ sims
def sim_games(D, G, P, T, n_sims, workers):
    """{game_id: {pid: {"on": bool[n], cat: int16[n]}}}, cached per game."""
    OUT.mkdir(parents=True, exist_ok=True)
    key = json.dumps({"settings": settings(), "sims": n_sims}, sort_keys=True, default=str)
    played = P[P.MIN > 0].groupby(["GAME_ID", "TEAM_ABBREVIATION"]).PLAYER_ID.apply(list).to_dict()
    want = G[G.game_id.isin(set(D.game_id))]
    out, todo = {}, []
    for r in want.itertuples():
        f = OUT / f"{r.game_id}.npz"
        if f.exists():
            z = np.load(f, allow_pickle=False)
            if str(z["key"]) == key:
                out[r.game_id] = unpack(z)
                continue
        todo.append(r)
    book = PR.PlayerBook(P)
    by_date = {}
    for r in todo:
        by_date.setdefault(r.date, []).append(r)
    t0 = time.time()
    for d, rs in sorted(by_date.items()):
        games = [sim.build_game(book, T, r.date, r.home, r.away,
                                {r.home: played.get((r.game_id, r.home), []), r.away: played.get((r.game_id, r.away), [])},
                                neutral=r.neutral) for r in rs]
        markets = [None if pd.isna(r.home_line) or pd.isna(r.total) else {"spread": -float(r.home_line), "total": float(r.total)}
                   for r in rs]
        base = int(pd.Timestamp(d).strftime("%Y%m%d"))
        sim.anchor(games, markets, workers, base)
        res = sim.simulate(games, n_sims, workers, base)
        for r, g, (sc, st) in zip(rs, games, res):
            arrs = {"key": np.array(key)}
            for pid, pi in g.pidx.items():
                arrs[f"{pid}_on"] = st[:, pi * sim.E.NSTAT + sim.E.ACT] == 1
                for c in CATS:
                    arrs[f"{pid}_{c}"] = sim.col(st, pi, c).astype(np.int16)
            np.savez_compressed(OUT / f"{r.game_id}.npz", **arrs)
            out[r.game_id] = unpack(arrs)
        print(f"  simmed {d}: {len(rs)} games ({time.time() - t0:.0f}s)", flush=True)
    return out


def unpack(z):
    g = {}
    for k in z.keys() if hasattr(z, "keys") else z:
        if k == "key":
            continue
        pid, what = k.rsplit("_", 1)
        g.setdefault(int(pid), {})[what] = np.asarray(z[k])
    return g


# ------------------------------------------------------------------ legs
def leg_table(D, S, P):
    """Every priced line with the sims' chance (raw, recalibrated) and whether it hit."""
    act = P[P.MIN > 0].drop_duplicates(["GAME_ID", "PLAYER_ID"]).set_index(["GAME_ID", "PLAYER_ID"])
    rows = []
    for (g, pid, cat), x in D[D.pid.notna()].groupby(["game_id", "pid", "cat"]):
        pid = int(pid)
        arr = S.get(g, {}).get(pid)
        if arr is None or (g, pid) not in act.index:
            continue                                         # not simmed / sat out (books void it)
        y = act.loc[(g, pid)]
        yv = {"pts": y.PTS, "reb": y.REB, "ast": y.AST, "pra": y.PTS + y.REB + y.AST}[cat]
        on = arr["on"]
        v = np.sort(arr[cat][on]) if on.sum() >= 100 else np.sort(arr[cat])
        p_over = 1 - np.searchsorted(v, x.line.to_numpy(), side="right") / len(v)
        over = (x.side == "Over").to_numpy()
        p_sim = np.where(over, p_over, 1 - p_over)
        cal = np.array([PL.calibrate(cat, float(q)) for q in p_over])
        p_cal = np.where(over, cal, 1 - cal)
        hit = np.where(over, yv > x.line.to_numpy(), yv < x.line.to_numpy())
        rows.append(x.assign(pid=pid, p_sim=p_sim, p_cal=p_cal, hit=hit.astype(float), actual=float(yv),
                             play=float(on.mean()), mins=float(arr.get("min", np.array([np.nan])).mean())))
    return pd.concat(rows, ignore_index=True)


# ------------------------------------------------------------------ the blend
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


# candidate blends: (logit inputs, one fit per stat?)
VARIANTS = {"price": (["l_impl"], False), "sims": (["l_sim"], False),
            "blend": (["l_impl", "l_sim"], True), "blend_cal": (["l_impl", "l_cal"], True)}


def fit_blend(x, cols, by_cat):
    """Logistic coefficients {stat or "_all": [a, b...]} on one book's lines."""
    W = {"_all": logit_fit(x[cols].to_numpy(), x.hit.to_numpy())}
    if by_cat:
        for c, xc in x.groupby("cat"):
            if len(xc) >= 2000:
                W[c] = logit_fit(xc[cols].to_numpy(), xc.hit.to_numpy())
    return W


def apply_blend(W, x, cols):
    p = np.empty(len(x))
    cats = x.cat.to_numpy()
    X = x[cols].to_numpy()
    for c in np.unique(cats):
        m = cats == c
        p[m] = predict(W.get(c, W["_all"]), X[m])
    return p


def iso_fit(p, y, bins=40):
    """Monotone map from a model's chance to how often such legs hit (PAV on quantile bins)."""
    b = pd.DataFrame({"p": p, "y": y}).groupby(pd.qcut(p, bins, duplicates="drop"), observed=True).agg(
        p=("p", "mean"), y=("y", "mean"), n=("y", "size"))
    ys = PL.pav(b.y.tolist(), b.n.tolist())
    return {"x": [0.0] + [round(float(v), 4) for v in b.p] + [1.0], "y": [0.0] + [round(float(v), 4) for v in ys] + [1.0]}


def crossfit(L):
    """Two folds by game day (alternating): each half scored with fits from the other half.
    Adds p_<variant> for every candidate and p_final - per book, the better of the two
    blends, recalibrated by an isotonic map fit on the training half."""
    days = sorted(L.date.unique())
    fold = {d: i % 2 for i, d in enumerate(days)}
    L = L.assign(fold=L.date.map(fold), l_impl=lg(L.p_impl), l_sim=lg(L.p_sim), l_cal=lg(L.p_cal)).reset_index(drop=True)
    for name, (cols, by_cat) in VARIANTS.items():
        L[f"p_{name}"] = np.nan
        for book in BOOKS:
            for f in (0, 1):
                tr = ((L.book == book) & (L.fold != f)).to_numpy()
                te = ((L.book == book) & (L.fold == f)).to_numpy()
                L.loc[te, f"p_{name}"] = apply_blend(fit_blend(L[tr], cols, by_cat), L[te], cols)
    choice = {}
    L["p_final"] = np.nan
    for book in BOOKS:
        x = L[L.book == book]
        ll = {n: scores(x[f"p_{n}"].to_numpy(), x.hit.to_numpy())["logloss"] for n in ("blend", "blend_cal")}
        choice[book] = min(ll, key=ll.get)
        cols = VARIANTS[choice[book]][0]
        for f in (0, 1):
            tr = ((L.book == book) & (L.fold != f)).to_numpy()
            te = ((L.book == book) & (L.fold == f)).to_numpy()
            W = fit_blend(L[tr], cols, True)
            iso = iso_fit(apply_blend(W, L[tr], cols), L.hit[tr].to_numpy())
            L.loc[te, "p_final"] = np.interp(apply_blend(W, L[te], cols), iso["x"], iso["y"])
    return L, choice


# ------------------------------------------------------------------ parlays replayed
def replay(L, S, prob, book):
    """Per game and per day: the picker's safe/big parlays on this book's overs, graded."""
    x = L[(L.book == book) & (L.side == "Over") & (L.play >= PL.MIN_PLAY) & L.d.between(*PL.LEG_ODDS)
          & (L[prob] >= 0.3)]
    if PL.STARTERS_ONLY and "starter" in x:
        x = x[x.starter == True]                                         # noqa: E712 (None = unknown)
    out = []
    by_day = {}
    for g, xg in x.groupby("game_id"):
        legs = []
        for r in xg.itertuples():
            arr = S[g][r.pid]
            legs.append({"gid": g, "pid": r.pid, "n": r.name, "t": "", "cat": r.cat, "line": r.line, "main": False,
                         "o": int(round(r.price)), "d": r.d, "p_sim": r.p_sim, "p_cal": r.p_cal, "p_fd": r.p_impl,
                         "p": getattr(r, prob), "hit": r.hit,
                         "_hit": (arr[r.cat] > r.line) & arr["on"], "_on": arr["on"]})
        by_day.setdefault(xg.date.iloc[0], []).extend(legs)
        pruned = PL.prune(legs)
        for kind, w in PL.WINDOWS.items():
            par = PL.choose(pruned, w, same_game=True)
            if par:
                out.append(grade_par(par, legs, "game", kind, xg.date.iloc[0]))
    # the day's pick: its most likely same-game parlay of each kind
    G_ = pd.DataFrame(out)
    if len(G_):
        for (d, kind), x in G_[G_.scope == "game"].groupby(["date", "kind"]):
            out.append({**x.loc[x.p.idxmax()].to_dict(), "scope": "daily"})
    return pd.DataFrame(out)


def grade_par(par, legs, scope, kind, d):
    hit = {(lg_["gid"], lg_["pid"], lg_["cat"], lg_["line"]): lg_["hit"] for lg_ in legs}
    won = all(hit[(q["gid"], q["pid"], q["cat"], q["line"])] == 1 for q in par["legs"])
    return {"scope": scope, "kind": kind, "date": d, "p": par["p"], "p_book": par["p_fd"], "d": par["d"], "won": won,
            "legs": " | ".join(f"{q['n']} {q['line'] + 0.5:g}+ {q['cat']} ({q['o']:+d})" for q in par["legs"])}


def summarize_parlays(R):
    rows = []
    for (scope, kind), x in R.groupby(["scope", "kind"]):
        units = np.where(x.won, x.d - 1, -1.0)
        rows.append({"scope": scope, "kind": kind, "n": len(x), "won": int(x.won.sum()), "hit": float(x.won.mean()),
                     "expected": float(x.p.mean()), "book_says": float(x.p_book.mean()), "odds": float(x.d.mean()),
                     "roi": float(units.mean()), "roi_se": float(units.std() / max(len(x), 1) ** 0.5)})
    return rows


def evaluate(L, S, season):
    """The live blend (fit on another season) against this season's lines: scores, calibration, parlays."""
    L = add_starters(L).reset_index(drop=True)
    L["p_live"] = [PL.blend(r.p_sim, r.p_cal, r.d, r.book, r.cat) for r in L.itertuples()]
    rep = {"season": season, "games": int(L.game_id.nunique()), "lines": int(len(L)), "scores": {}, "parlays": {}}
    print(f"\nOUT OF SEASON: blend.json (fit on {json.loads(PL.BLEND_PATH.read_text())['fanduel']['season']}) on {season}")
    for book in BOOKS:
        x = L[L.book == book]
        s = {"live blend": scores(x.p_live.to_numpy(), x.hit.to_numpy()),
             "raw price": scores(x.p_impl.to_numpy(), x.hit.to_numpy()),
             "raw sims": scores(x.p_sim.to_numpy(), x.hit.to_numpy())}
        # the price alone, refit on this season (a generous baseline: it sees this season's results)
        w = logit_fit(lg(x.p_impl.to_numpy())[:, None], x.hit.to_numpy())
        s["price refit in-season"] = scores(predict(w, lg(x.p_impl.to_numpy())[:, None]), x.hit.to_numpy())
        rep["scores"][book] = s
        print(f"  {book:<10} " + "  ".join(f"{k} {v['logloss']:.4f}/{v['brier']:.4f}" for k, v in s.items()))
    ov = L[L.side == "Over"]
    bins = [0, .3, .5, .6, .7, .8, .85, .9, .95, 1]
    b = ov.groupby(pd.cut(ov.p_live, bins), observed=True).agg(p=("p_live", "mean"), hit=("hit", "mean"), n=("hit", "size"))
    print("  calibration, overs: " + "  ".join(f"{r.p:.2f}->{r.hit:.2f}" for r in b.itertuples()))
    L["p_price"] = L.p_impl                                 # the book's own chance, margin included
    for book in BOOKS:
        for prob in ("p_live", "p_price"):
            R = replay(L, S, prob, book)
            if R.empty:
                continue
            rows = summarize_parlays(R)
            rep["parlays"][f"{book}_{prob}"] = rows
            for r in rows:
                print(f"  {book:<10} {prob:<8} {r['scope']:<5} {r['kind']:<4} n={r['n']:>3}  won {r['won']:>3} "
                      f"({r['hit']:.0%}; expected {r['expected']:.0%}, book {r['book_says']:.0%})  avg odds {r['odds']:.2f}  "
                      f"ROI {r['roi']:+.1%} (+/- {r['roi_se']:.0%})", flush=True)
    # single overs the blend rates 3%+ above the price
    rep["value"] = {}
    for book in BOOKS:
        x = ov[(ov.book == book) & ov.d.between(*PL.LEG_ODDS)]
        sel = x[x.p_live * x.d - 1 >= 0.03]
        u = np.where(sel.hit == 1, sel.d - 1, -1)
        rep["value"][book] = {"n": int(len(sel)), "players": int(sel.groupby(["game_id", "pid"]).ngroups),
                              "hit": float(sel.hit.mean()), "roi": float(u.mean())}
        print(f"  {book:<10} single overs EV>=3%: {len(sel)} bets  hit {sel.hit.mean():.1%}  ROI {u.mean():+.1%}")
    (OUT / f"report_eval_{season}.json").write_text(json.dumps(rep, indent=1, default=float))
    # the page shows this check next to the in-season backtest
    blend = json.loads(PL.BLEND_PATH.read_text())
    for code, book in (("FD", "fanduel"), ("DK", "draftkings")):
        par = {f"game_{r['kind']}": {k: r[k] for k in ("n", "won", "hit", "expected", "roi")}
               for r in rep["parlays"].get(f"{book}_p_live", []) if r["scope"] == "game"}
        blend.setdefault("backtest", {}).setdefault(code, {})["out_of_season"] = {
            "season": season, "games": rep["games"], **par, "single": rep["value"][book]}
    PL.BLEND_PATH.write_text(json.dumps(blend, indent=1))


# ------------------------------------------------------------------ main
def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--season", default="2025-26")
    ap.add_argument("--sims", type=int, default=5000)
    ap.add_argument("--workers", type=int, default=15)
    ap.add_argument("--eval", action="store_true",
                    help="out of season: score the live blend.json on this season's lines (no refit; the result is added to blend.json's backtest notes)")
    args = ap.parse_args()
    t0 = time.time()
    legs_path = OUT / f"legs_raw_{args.season}.parquet"
    i = data.SEASONS.index(args.season)
    seasons = data.SEASONS[max(0, i - 1):i + 1]
    P, T, L0 = data.player_logs(seasons), data.team_logs(seasons), data.all_lines(seasons)
    G = M.build_games(P, T, L0)
    D, unknown = attach_ids(prices(args.season), G, P)
    print(f"{len(D):,} prices on {D.game_id.nunique()} games; matched players on {D.pid.notna().mean():.1%} "
          f"(the rest sat out or have unmatched names: {sorted(unknown.items(), key=lambda t: -t[1])[:8]})", flush=True)
    S = sim_games(D, G, P, T, args.sims, args.workers)
    L = add_starters(leg_table(D, S, P))
    L.to_parquet(legs_path)
    print(f"{len(L):,} graded lines ({(L.side == 'Over').mean():.0%} overs), {time.time() - t0:.0f}s", flush=True)
    if args.eval:
        return evaluate(L, S, args.season)
    L, choice = crossfit(L)
    rep = {"season": args.season, "games": int(L.game_id.nunique()), "lines": int(len(L)), "choice": choice}

    print("\nOUT-OF-SAMPLE SCORE, logloss/brier (lower is better; folds by game day)")
    rep["scores"] = {}
    names = list(VARIANTS) + ["final"]
    for book in BOOKS:
        x = L[L.book == book]
        s = {name: scores(x[f"p_{name}"].to_numpy(), x.hit.to_numpy()) for name in names}
        s["raw price"] = scores(x.p_impl.to_numpy(), x.hit.to_numpy())
        s["raw sims"] = scores(x.p_sim.to_numpy(), x.hit.to_numpy())
        rep["scores"][book] = s
        print(f"  {book:<10} (live blend uses {choice[book]})\n    " + "  ".join(f"{k} {v['logloss']:.4f}/{v['brier']:.4f}" for k, v in s.items()))
        for c, xc in x.groupby("cat"):
            print(f"    {c:<4} n={len(xc):>6}  " + "  ".join(
                f"{k} {scores(xc[f'p_{k}'].to_numpy(), xc.hit.to_numpy())['logloss']:.4f}" for k in ("price", "sims", "blend", "final")))

    print("\nCALIBRATION, overs (chance given -> how often it hit)")
    bins = [0, .3, .5, .6, .7, .8, .85, .9, .95, 1]
    ov = L[L.side == "Over"]
    rep["calibration"] = {}
    for col in ("p_impl", "p_sim", "p_cal", "p_price", "p_blend", "p_final"):
        b = ov.groupby(pd.cut(ov[col], bins), observed=True).agg(p=(col, "mean"), hit=("hit", "mean"), n=("hit", "size"))
        rep["calibration"][col] = [{"p": round(r.p, 3), "hit": round(r.hit, 3), "n": int(r.n)} for r in b.itertuples()]
        print(f"  {col:<8} " + "  ".join(f"{r.p:.2f}->{r.hit:.2f}" for r in b.itertuples()))

    print("\nVALUE: overs at -10000 to +200 the model rates above the price (flat 1 unit each, out of sample)")
    rep["value"] = {}
    for book in BOOKS:
        x = ov[(ov.book == book) & ov.d.between(*PL.LEG_ODDS)]
        allroi = float(np.where(x.hit == 1, x.d - 1, -1).mean())
        print(f"  {book:<10} every over: {len(x)} bets  ROI {allroi:+.1%}")
        for name in ("price", "sims", "final"):
            ev = x[f"p_{name}"] * x.d - 1
            for th in (0.0, 0.03, 0.06):
                sel = x[ev > th]
                if len(sel) < 30:
                    continue
                u = np.where(sel.hit == 1, sel.d - 1, -1)
                rep["value"][f"{book}_{name}_{th}"] = {"n": int(len(sel)), "hit": float(sel.hit.mean()), "roi": float(u.mean())}
                print(f"  {book:<10} {name:<6} EV>{th:.0%}: {len(sel):>6} bets  hit {sel.hit.mean():.1%}  ROI {u.mean():+.1%} "
                      f"(+/- {u.std() / len(u) ** 0.5:.1%})")

    print("\nPARLAYS REPLAYED ON REAL PRICES (same-game ROI uses the legs' prices multiplied: the book's own SGP price is usually lower)")
    rep["parlays"] = {}
    for book in BOOKS:
        for prob in ("p_final", "p_price", "p_sims"):
            R = replay(L, S, prob, book)
            if R.empty:
                continue
            rows = summarize_parlays(R)
            rep["parlays"][f"{book}_{prob}"] = rows
            for r in rows:
                print(f"  {book:<10} {prob:<8} {r['scope']:<5} {r['kind']:<4} n={r['n']:>3}  won {r['won']:>3} "
                      f"({r['hit']:.0%}; expected {r['expected']:.0%}, book {r['book_says']:.0%})  avg odds {r['odds']:.2f}  "
                      f"ROI {r['roi']:+.1%} (+/- {r['roi_se']:.0%})", flush=True)
            if prob == "p_final":
                R.to_csv(OUT / f"parlays_{book}.csv", index=False)

    # the live blend, per book: refit on every day
    blend = {}
    for book in BOOKS:
        x = L[L.book == book]
        cols = VARIANTS[choice[book]][0]
        W = fit_blend(x, cols, True)
        blend[book] = {"sims": "cal" if choice[book] == "blend_cal" else "raw",
                       "coef": {c: [round(float(v), 4) for v in w] for c, w in W.items()},
                       "iso": iso_fit(apply_blend(W, x, cols), x.hit.to_numpy()), "n": int(len(x)), "season": args.season}
    blend["backtest"] = {}
    for code, book, label in (("FD", "fanduel", "FanDuel"), ("DK", "draftkings", "DraftKings")):
        bt = {"book": label, "season": args.season, "games": rep["games"]}
        for r in rep["parlays"].get(f"{book}_p_final", []):
            scope = "slate" if r["scope"] == "daily" else "game"
            bt[f"{scope}_{r['kind']}"] = {k: r[k] for k in ("n", "won", "hit", "expected", "roi")}
        v = rep["value"].get(f"{book}_final_0.03")
        if v:
            bt["single"] = {"n": v["n"], "hit": v["hit"], "roi": v["roi"]}
        bt["note"] = (f"Same-game returns use the three prices multiplied; {label}'s own same-game price is usually "
                      "lower, so the real return is a little worse.")
        blend["backtest"][code] = bt
    PL.BLEND_PATH.write_text(json.dumps(blend, indent=1))
    rep["blend"] = {k: v for k, v in blend.items() if k != "backtest"}
    print(f"\nblend.json written (sims input per book: {choice})")
    (OUT / "report.json").write_text(json.dumps(rep, indent=1, default=float))
    L.drop(columns=["l_impl", "l_sim", "l_cal"]).to_parquet(OUT / "legs.parquet")
    print(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
