"""Fit and save the parameters for a week: python -m nflsim.fit [season week]"""
import sys
import time

from . import data, params


def fit_week(asof):
    pbp = data.load_pbp(through=asof)
    act = data.load_activity(asof[0] - 2)
    pm = data.position_map(data.load_players())
    return params.fit_all(pbp, act, pm, asof)


if __name__ == "__main__":
    asof = (int(sys.argv[1]), int(sys.argv[2])) if len(sys.argv) > 2 else None
    t = time.time()
    if asof is None:
        from .matchups import current_week
        asof = current_week()
    prm = fit_week(asof)
    params.save(prm, data.config.DATA_DIR / "sim_params.pkl")
    print(f"fitted {asof} in {time.time() - t:.0f}s")
