"""Recompute only the usage shares in the backtest's cached weekly fits, in
parallel, into data/backtest/<sub>/ - so a usage change can be graded without
refitting everything else.

    python -m nflsim.refit_usage share
    python -m nflsim.backtest --params-sub share --tag v4
"""
import sys
from multiprocessing import Pool

import pandas as pd

from . import data, params as P
from .backtest import BT_DIR


def one(args):
    path, sub = args
    prm = P.load(path)
    asof = tuple(prm["asof"])
    pbp = data.load_pbp(through=asof)
    act = data.load_activity(asof[0] - 2)
    pm = data.position_map(data.load_players())
    df = P.prepare(pbp)
    df["receiver_pos"] = df.receiver_player_id.map(pm)
    df["rusher_pos"] = df.rusher_player_id.map(pm)
    df["sneak"] = df.designed_run & (df.rusher_pos == "QB") & (df.ydstogo <= 2)
    widx = P.week_index(pd.concat([df[["season", "week"]], pd.DataFrame({"season": [asof[0]], "week": [asof[1]]})]))
    prm["usage"] = P.fit_usage(act, df, asof, widx)
    out = BT_DIR / sub / path.name
    P.save(prm, out)
    return asof


def main():
    sub = sys.argv[1]
    (BT_DIR / sub).mkdir(parents=True, exist_ok=True)
    paths = sorted(BT_DIR.glob("params_*.pkl"))
    with Pool(8) as pool:
        for asof in pool.imap_unordered(one, [(p, sub) for p in paths]):
            print("refit usage", asof, flush=True)


if __name__ == "__main__":
    main()
