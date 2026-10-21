"""Grid over the rating model's settings, scored walk-forward (choose on 2022-25, report 2025-26).

    python -m nbasim.tune
"""
import itertools
import sys
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd

from . import data, model as M

GRID = {"PM_WEIGHT": [0.0, 0.05, 0.15, 0.4], "LAM_PLAYER": [8.0, 25.0]}
_G = _PG = None


def _init():
    global _G, _PG
    P, T, L = data.player_logs(data.SEASONS[:-1]), data.team_logs(data.SEASONS[:-1]), data.all_lines(data.SEASONS[:-1])
    _G = M.build_games(P, T, L)
    _PG = M.player_games(P)
    M.prep_for(_G, _PG)          # from the disk cache built before the pool starts


def score(D, seasons):
    d = D[D.pred.notna() & D.margin.notna() & D.season.isin(seasons)]
    sp = -d.home_line
    cov = d.margin - sp
    win = np.where(d.pred > sp, cov > 0, cov < 0)
    push = cov == 0
    w, l = int((win & ~push).sum()), int((~win & ~push).sum())
    return {"mae": float((d.pred - d.margin).abs().mean()), "mkt": float((sp - d.margin).abs().mean()),
            "su": float(((d.pred > 0) == (d.margin > 0)).mean()), "ats": w / max(w + l, 1), "n": len(d)}


def run(cfg):
    for k, v in cfg.items():
        setattr(M, k, v)
    F = M.build_features(_G, _PG)
    D = M.walk_forward(F, _G)
    return cfg, score(D, ["2022-23", "2023-24", "2024-25"]), score(D, ["2025-26"])


def main():
    sys.stdout.reconfigure(errors="replace")
    cfgs = [dict(zip(GRID, v)) for v in itertools.product(*GRID.values())]
    _init()                      # build (or load) the shared regression rows once, here
    with ProcessPoolExecutor(max_workers=9, initializer=_init) as ex:
        out = list(ex.map(run, cfgs))
    out.sort(key=lambda r: r[1]["mae"])
    for cfg, dev, hold in out:
        print(f"{cfg}  dev MAE {dev['mae']:.3f} (mkt {dev['mkt']:.3f}) SU {dev['su']:.1%} ATS {dev['ats']:.1%}"
              f"  | 2025-26 MAE {hold['mae']:.3f} (mkt {hold['mkt']:.3f}) SU {hold['su']:.1%} ATS {hold['ats']:.1%}")


if __name__ == "__main__":
    main()
