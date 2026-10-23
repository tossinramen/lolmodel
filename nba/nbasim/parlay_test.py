"""The safe parlays (+100 to +150, three legs from one game) replayed on every 2025-26 game we
have real FanDuel / DraftKings prices for, using only what was known before each game:

  - the sims of each game use rates as of its date (as always);
  - each game day's legs get their chances from a blend fit only on earlier lines (2024-25's,
    then 2025-26's from the days before), refit day by day.

Compares leg rules: how short a leg may be (the old rule allowed -2500 legs) and how long.

    python -m nbasim.parlay_test          # needs props_bt's cached sims and legs (run it first)
    python -m nbasim.parlay_test --csv    # the live rule's parlays, leg by leg -> nba/data/exports/
"""
import sys
import time

import numpy as np
import pandas as pd

from . import parlay as PL
from . import props_bt as B

RULES = {"old: legs 1.04+": (1.04, 3.0), "new: legs 1.10+": (1.10, 3.0), "balanced: legs 1.10-1.80": (1.10, 1.80)}
SAFE = (2.001, 2.499)


def walk_forward(L, L_prev):
    """p_wf: each day's lines scored by a blend fit only on lines from before that day."""
    cols = B.VARIANTS["blend_cal"][0]
    prep = lambda x: x.assign(l_impl=B.lg(x.p_impl), l_sim=B.lg(x.p_sim), l_cal=B.lg(x.p_cal))
    L, L_prev = prep(L).reset_index(drop=True), prep(L_prev)
    L["p_wf"] = np.nan
    for book in B.BOOKS:
        prev = L_prev[L_prev.book == book]
        for d in sorted(L.date.unique()):
            tr = pd.concat([prev, L[(L.book == book) & (L.date < d)]], ignore_index=True)
            te = ((L.book == book) & (L.date == d)).to_numpy()
            W = B.fit_blend(tr, cols, True)
            iso = B.iso_fit(B.apply_blend(W, tr, cols), tr.hit.to_numpy())
            L.loc[te, "p_wf"] = np.interp(B.apply_blend(W, L[te], cols), iso["x"], iso["y"])
    return L


def load_sims(gids):
    return {g: B.unpack(np.load(B.OUT / f"{g}.npz")) for g in gids}


CAT_NAME = {"pts": "points", "reb": "rebounds", "ast": "assists", "pr": "pts+reb", "pa": "pts+ast",
            "ra": "reb+ast", "pra": "pts+reb+ast"}
EXPORT = B.data.CACHE.parent / "exports"


def american(d):
    a = PL.american(d)
    return f"{a:+d}"


def export(L, S, rule="new: legs 1.10+"):
    """One safe parlay per game (and the day's top pick) under the live rule, leg by leg, as CSV."""
    PL.LEG_ODDS = RULES[rule]
    rows = []
    for book in B.BOOKS:
        x = L[(L.book == book) & (L.side == "Over") & (L.play >= PL.MIN_PLAY) & L.d.between(*PL.LEG_ODDS)
              & (L.p_wf >= 0.3)]
        if PL.STARTERS_ONLY and "starter" in x:
            x = x[x.starter == True]                                     # noqa: E712
        for g, xg in x.groupby("game_id"):
            legs = []
            for r in xg.itertuples():
                arr = S[g][r.pid]
                legs.append({"gid": g, "pid": r.pid, "n": r.name, "t": "", "cat": r.cat, "line": r.line,
                             "o": int(round(r.price)), "d": r.d, "p_fd": r.p_impl, "p": r.p_wf, "hit": r.hit,
                             "actual": r.actual, "_hit": (arr[r.cat] > r.line) & arr["on"], "_on": arr["on"]})
            par = PL.choose(PL.prune(legs), SAFE, same_game=True)
            if not par:
                continue
            r0 = xg.iloc[0]
            row = {"date": r0.date, "game": f"{r0.away} @ {r0.home}", "book": "FanDuel" if book == "fanduel" else "DraftKings",
                   "parlay_odds": american(par["d"]), "decimal": round(par["d"], 2), "our_chance": round(par["p"], 3),
                   "book_chance": round(par["p_fd"], 3),
                   "hit": "YES" if all(lg["hit"] == 1 for lg in par["legs"]) else "NO"}
            for i, lg in enumerate(par["legs"], 1):
                row.update({f"leg{i}_player": lg["n"], f"leg{i}_bet": f"{lg['line'] + 0.5:g}+ {CAT_NAME[lg['cat']]}",
                            f"leg{i}_odds": f"{lg['o']:+d}", f"leg{i}_our_chance": round(lg["p"], 3),
                            f"leg{i}_actual": int(lg["actual"]), f"leg{i}_hit": "YES" if lg["hit"] == 1 else "NO"})
            rows.append(row)
    G = pd.DataFrame(rows).sort_values(["date", "book", "game"])
    T = G.loc[G.groupby(["date", "book"]).our_chance.idxmax()].sort_values(["date", "book"])
    EXPORT.mkdir(parents=True, exist_ok=True)
    paths = (EXPORT / "safe_parlays_2025-26_every_game.csv", EXPORT / "safe_parlays_2025-26_top_pick_of_day.csv")
    G.to_csv(paths[0], index=False)
    T.to_csv(paths[1], index=False)
    for (lab, df), path in zip((("every game", G), ("top pick of the day", T)), paths):
        s = df.groupby("book").hit.agg(lambda h: f"{(h == 'YES').sum()}/{len(h)} hit")
        print(f"{lab}: {', '.join(f'{b} {v}' for b, v in s.items())} -> {path}")


def main():
    sys.stdout.reconfigure(errors="replace")
    t0 = time.time()
    L = pd.read_parquet(B.OUT / "legs_raw_2025-26.parquet")
    L_prev = pd.read_parquet(B.OUT / "legs_raw_2024-25.parquet")
    L = B.add_starters(walk_forward(L, L_prev))
    S = load_sims(L.game_id.unique())
    print(f"{L.game_id.nunique()} games, {L.date.nunique()} game days of 2025-26; blends refit day by day "
          f"({time.time() - t0:.0f}s)\n")
    if "--csv" in sys.argv:
        return export(L, S)
    PL.WINDOWS = {"safe": SAFE}
    rows = []
    for rule, odds in RULES.items():
        PL.LEG_ODDS = odds
        for book in B.BOOKS:
            R = B.replay(L, S, "p_wf", book)
            for scope, x in R.groupby("scope"):
                legs = x.legs.str.split(" \\| ")
                prices = legs.map(lambda ls: [int(s.rsplit("(", 1)[1].rstrip(")")) for s in ls])
                dec = prices.map(lambda ps: sorted(PL.dec(p) for p in ps))
                u = np.where(x.won, x.d - 1, -1.0)
                rows.append({"rule": rule, "book": book, "scope": scope, "n": len(x), "won": int(x.won.sum()),
                             "hit": x.won.mean(), "expected": x.p.mean(), "odds": x.d.mean(), "roi": u.mean(),
                             "roi_se": u.std() / len(u) ** 0.5,
                             "shortest": np.mean([v[0] for v in dec]), "longest": np.mean([v[-1] for v in dec])})
                x.to_csv(B.OUT / f"parlay_test_{book}_{scope}_{rule.split(':')[0]}.csv", index=False)
    T = pd.DataFrame(rows)
    for scope, lab in (("game", "EVERY GAME (one safe parlay a game)"), ("daily", "THE DAY'S PICK (most likely of the day)")):
        print(lab)
        for r in T[T.scope == scope].itertuples():
            print(f"  {r.rule:<26} {r.book:<10} {r.won:>3}/{r.n:<3} hit {r.hit:.0%} (we said {r.expected:.0%})  "
                  f"avg odds {r.odds:.2f}  return {r.roi:+.1%} (+/- {r.roi_se:.0%})  "
                  f"legs: shortest {r.shortest:.2f}, longest {r.longest:.2f}")
        print()
    T.to_csv(B.OUT / "parlay_test.csv", index=False)
    print(f"done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
