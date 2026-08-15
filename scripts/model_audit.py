"""Is the model actually good? Three questions the headline AUC doesn't answer.

1. What do dumb baselines get? (blue side, higher player-Elo)
2. Does the DRAFT bar add anything once you know the team bar's confidence?
   (the "both bars agree" filter may just be re-selecting easy games)
3. Are the probabilities calibrated? (what matters for bet sizing)

Standard split: train <2026, test 2026.

Run:  python scripts/model_audit.py
"""
import sys

import numpy as np

sys.path.insert(0, "model")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from train_model import (load_matches, load_counters, build_features,
                         fit_models, predict_ens, N_DRAFT, FEATURES)

PELO = FEATURES.index("pelo_diff")
ELO = FEATURES.index("elo_diff")


def main():
    games = load_matches()
    counters, _ = load_counters()
    X, y, _ = build_features(games, counters, region_aware=True)
    yrs = np.array([g["year"] for g in games])
    tr, te = yrs < 2026, yrs == 2026

    cols = list(range(N_DRAFT))
    sc, lr, gb = fit_models(X[tr], y[tr], yrs[tr])
    _, _, p_full = predict_ens(sc, lr, gb, X[te])
    scd, lrd, gbd = fit_models(X[tr], y[tr], yrs[tr], cols=cols)
    _, _, p_draft = predict_ens(scd, lrd, gbd, X[te], cols=cols)

    yte = y[te].astype(bool)
    tot = len(yte)
    full_blue, draft_blue = p_full > 0.5, p_draft > 0.5
    agree = full_blue == draft_blue
    conf_f = np.abs(p_full - 0.5) + 0.5

    def rate(mask, pick):
        n = int(mask.sum())
        if not n:
            return None, 0
        return 100 * (pick[mask] == yte[mask]).sum() / n, n

    print(f"\n2026 test games: {tot}\n")

    print("1. BASELINES - what you get for free")
    print("-" * 66)
    for lab, pick in (
            ("always pick blue side", np.ones(tot, bool)),
            ("pick higher player-Elo (pelo_diff sign)", X[te][:, PELO] > 0),
            ("pick higher team-Elo (elo_diff sign)", X[te][:, ELO] > 0),
            ("draft bar only", draft_blue),
            ("FULL MODEL (draft + team)", full_blue)):
        r, n = rate(np.ones(tot, bool), pick)
        print(f"  {lab:<42} {r:>5.1f}%")

    print("\n2. DOES THE DRAFT BAR ADD ANYTHING?")
    print("   within each team-bar confidence bin, split by draft agreement")
    print("-" * 66)
    print(f"  {'team bar conf':<16} {'draft AGREES':>18} {'draft DISAGREES':>20}")
    for lo, hi in ((0.50, 0.55), (0.55, 0.60), (0.60, 0.65),
                   (0.65, 0.75), (0.75, 1.01)):
        m = (conf_f >= lo) & (conf_f < hi)
        ra, na = rate(m & agree, full_blue)
        rd, nd = rate(m & ~agree, full_blue)
        sa = f"{ra:5.1f}% (n={na})" if ra is not None else "     - "
        sd = f"{rd:5.1f}% (n={nd})" if rd is not None else "     - "
        print(f"  {100*lo:.0f}-{100*hi:.0f}%{'':<10} {sa:>18} {sd:>20}")

    print("\n   selector comparison at matched sample size:")
    order = np.argsort(-conf_f)
    n_agree = int(agree.sum())
    top = np.zeros(tot, bool)
    top[order[:n_agree]] = True
    ra, _ = rate(agree, full_blue)
    rt, _ = rate(top, full_blue)
    print(f"     'both bars agree'                  n={n_agree}  {ra:.1f}%")
    print(f"     'top {n_agree} by team-bar confidence'  n={n_agree}  {rt:.1f}%")
    print(f"     -> agreement filter is "
          f"{'WORSE' if rt > ra else 'better'} by {abs(rt-ra):.1f}pp")

    print("\n3. CALIBRATION (full model, 2026)")
    print("-" * 66)
    print(f"  {'predicted':<14} {'actual':>8} {'n':>7}   gap")
    p_fav = np.maximum(p_full, 1 - p_full)
    won = full_blue == yte
    for lo, hi in ((0.50, 0.55), (0.55, 0.60), (0.60, 0.65), (0.65, 0.70),
                   (0.70, 0.75), (0.75, 0.80), (0.80, 1.01)):
        m = (p_fav >= lo) & (p_fav < hi)
        n = int(m.sum())
        if not n:
            continue
        pred, act = 100 * p_fav[m].mean(), 100 * won[m].mean()
        print(f"  {100*lo:.0f}-{100*hi:.0f}%{'':<7} {act:>7.1f}% {n:>7}   "
              f"{act-pred:+5.1f}pp")

    print(f"\n  max confidence the model ever reaches: {100*p_fav.max():.1f}%")
    print(f"  games above 75%: {int((p_fav>=0.75).sum())} "
          f"({100*(p_fav>=0.75).mean():.1f}%)")


if __name__ == "__main__":
    main()
