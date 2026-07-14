"""Calibration check on the 2026 holdout: when the model says the favorite
has X% to win, does the favorite actually win X% of the time?

Run from repo root:  python model/calibration_check.py
(Reuses train_model's point-in-time feature builder; takes a few minutes.)
"""
import numpy as np

from train_model import (TEST_YEAR, build_features, fit_models, load_counters,
                         load_matches, predict_ens)


def main():
    print("Loading data...")
    games = load_matches()
    counters, _ = load_counters()
    print("Building point-in-time features...")
    X, y, _ = build_features(games, counters, region_aware=True)
    yrs = np.array([g["year"] for g in games])
    tr, te = yrs < TEST_YEAR, yrs >= TEST_YEAR

    scaler, lr, lgbm = fit_models(X[tr], y[tr], yrs[tr])
    _, _, p = predict_ens(scaler, lr, lgbm, X[te])
    yt = y[te]

    fav_p = np.maximum(p, 1 - p)               # confidence in the favorite
    fav_won = (p > 0.5) == (yt == 1)

    print(f"\nCALIBRATION ON {TEST_YEAR} ({te.sum()} games)")
    print("If 'actual' is consistently BELOW 'predicted', the model is")
    print("overconfident in favorites (what leakage would look like).")
    print("-" * 62)
    print(f"  {'bucket':<12}{'games':>7}{'predicted':>11}{'actual':>9}"
          f"{'gap':>8}")
    edges = [0.50, 0.55, 0.60, 0.65, 0.70, 0.75, 0.80, 1.001]
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (fav_p >= lo) & (fav_p < hi)
        if m.sum() == 0:
            continue
        pred, act = fav_p[m].mean(), fav_won[m].mean()
        print(f"  {lo:.2f}-{min(hi, 1.0):.2f}   {m.sum():>7}{pred:>10.1%}"
              f"{act:>9.1%}{act - pred:>+8.1%}")

    print("-" * 62)
    print(f"  overall favorite win rate: {fav_won.mean():.1%} "
          f"(mean predicted {fav_p.mean():.1%})")
    print(f"  underdog wins: {(~fav_won).sum()} of {te.sum()} "
          f"({(~fav_won).mean():.1%}) - expected, not a bug")

    conf = fav_p >= 0.70
    if conf.sum():
        print(f"  when model is >=70% confident ({conf.sum()} games): "
              f"favorite won {fav_won[conf].mean():.1%}")


if __name__ == "__main__":
    main()
