"""Does a leg rule improve the parlays the picker actually makes? Safe parlays (+100 to +150), one per
game and book, on both priced seasons:

  2025-26  each day's chances from a blend fit only on earlier days (parlay_test.walk_forward)
  2024-25  the live blend (fit on 2025-26), so out of sample

Rules: all legs (today's), starters only (official starting lineups), starters only and no assists.

    python -m nbasim.parlay_rules
"""
import sys

import numpy as np
import pandas as pd

from . import parlay as PL
from . import props_bt as B
from .parlay_lab import STARTERS
from .parlay_test import SAFE, load_sims, walk_forward

RULES = {"all legs (today)": lambda L: L,
         "starters only": lambda L: L[L.starter == True],                              # noqa: E712
         "starters only, no assists": lambda L: L[(L.starter == True) & (L.cat != "ast")]}  # noqa: E712


def season_legs(season):
    L = pd.read_parquet(B.OUT / f"legs_raw_{season}.parquet")
    if season == "2025-26":
        L = walk_forward(L, pd.read_parquet(B.OUT / "legs_raw_2024-25.parquet")).rename(columns={"p_wf": "p"})
    else:
        L["p"] = [PL.blend(r.p_sim, r.p_cal, r.d, r.book, r.cat) for r in L.itertuples()]
    st = pd.read_parquet(STARTERS).drop_duplicates(["game_id", "pid"]).set_index(["game_id", "pid"]).starter
    L["starter"] = [st.get((g, int(p))) for g, p in zip(L.game_id, L.pid)]
    return L


def main():
    sys.stdout.reconfigure(errors="replace")
    PL.WINDOWS = {"safe": SAFE}
    for season in ("2025-26", "2024-25"):
        L = season_legs(season)
        S = load_sims(L.game_id.unique())
        print(f"\n{season}: {L.game_id.nunique()} games")
        for name, rule in RULES.items():
            for book in B.BOOKS:
                R = B.replay(rule(L), S, "p", book)
                for scope, x in R.groupby("scope"):
                    u = np.where(x.won, x.d - 1, -1.0)
                    print(f"  {name:<27} {book:<10} {'per game' if scope == 'game' else 'top pick':<9} "
                          f"{int(x.won.sum()):>3}/{len(x):<3} hit {x.won.mean():.0%} (we said {x.p.mean():.0%})  "
                          f"return {u.mean():+.1%} (+/- {u.std() / len(u) ** 0.5:.0%})", flush=True)


if __name__ == "__main__":
    main()
