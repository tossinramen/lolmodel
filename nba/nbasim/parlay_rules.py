"""Does a leg rule improve the parlays the picker actually makes? Safe parlays (+100 to +150), one per
game and book, on both priced seasons:

  2025-26  each day's chances from a blend fit only on earlier days (parlay_test.walk_forward)
  2024-25  the live blend (fit on 2025-26), so out of sample

Rules are filters on the legs (and, for the spread rules, on the game: all three legs share it).
"Avg minutes" = his average over his last 10 games before that day; "spread" = the game's closing
line, either side.

    python -m nbasim.parlay_rules
"""
import sys

import numpy as np
import pandas as pd

from . import data, model as M
from . import parlay as PL
from . import props_bt as B
from .parlay_lab import STARTERS
from .parlay_test import SAFE, load_sims, walk_forward

RULES = {
    "starters only (today)": lambda L: L[L.starter == True],                                         # noqa: E712
    "avg 30+ min": lambda L: L[L.avg_min >= 30],
    "avg 30+ min, spread <= 7.5": lambda L: L[(L.avg_min >= 30) & (L.spread_abs <= 7.5)],
    "avg 30+ min, spread <= 5.5": lambda L: L[(L.avg_min >= 30) & (L.spread_abs <= 5.5)],
    "avg 32+ min, spread <= 7.5": lambda L: L[(L.avg_min >= 32) & (L.spread_abs <= 7.5)],
}


def season_legs(season):
    L = pd.read_parquet(B.OUT / f"legs_raw_{season}.parquet")
    if season == "2025-26":
        L = walk_forward(L, pd.read_parquet(B.OUT / "legs_raw_2024-25.parquet")).rename(columns={"p_wf": "p"})
    else:
        L["p"] = [PL.blend(r.p_sim, r.p_cal, r.d, r.book, r.cat) for r in L.itertuples()]
    st = pd.read_parquet(STARTERS).drop_duplicates(["game_id", "pid"]).set_index(["game_id", "pid"]).starter
    L["starter"] = [st.get((g, int(p))) for g, p in zip(L.game_id, L.pid)]
    # his average minutes over his last 10 games before the day, and the game's spread
    i = data.SEASONS.index(season)
    P = data.player_logs(data.SEASONS[max(0, i - 1):i + 1])
    p = P[P.MIN > 0].sort_values("GAME_DATE")
    p = p.assign(avg10=p.groupby("PLAYER_ID").MIN.transform(lambda m: m.shift(1).rolling(10, min_periods=3).mean()))
    avg = p.drop_duplicates(["GAME_ID", "PLAYER_ID"]).set_index(["GAME_ID", "PLAYER_ID"]).avg10
    L["avg_min"] = [avg.get((g, int(pid)), np.nan) for g, pid in zip(L.game_id, L.pid)]
    T, L0 = data.team_logs(data.SEASONS[max(0, i - 1):i + 1]), data.all_lines(data.SEASONS[max(0, i - 1):i + 1])
    G = M.build_games(P, T, L0).set_index("game_id")
    L["spread_abs"] = L.game_id.map(G.home_line).abs()
    return L


def main():
    sys.stdout.reconfigure(errors="replace")
    PL.WINDOWS = {"safe": SAFE}
    PL.STARTERS_ONLY = False                 # the rules below do the filtering
    for season in ("2025-26", "2024-25"):
        L = season_legs(season)
        S = load_sims(L.game_id.unique())
        print(f"\n{season}: {L.game_id.nunique()} games  (break-even at these odds: about 49-50% hits)")
        for name, rule in RULES.items():
            for book in B.BOOKS:
                R = B.replay(rule(L), S, "p", book)
                x = R[R.scope == "game"]
                if x.empty:
                    continue
                u = np.where(x.won, x.d - 1, -1.0)
                print(f"  {name:<28} {book:<10} {int(x.won.sum()):>3}/{len(x):<3} hit {x.won.mean():.0%} "
                      f"(we said {x.p.mean():.0%})  return {u.mean():+.1%} (+/- {u.std() / len(u) ** 0.5:.0%})", flush=True)


if __name__ == "__main__":
    main()
