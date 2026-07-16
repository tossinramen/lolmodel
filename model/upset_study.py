"""Upset case study on the 2026 holdout.

Answers:
  1. How many upsets happened (model favorite lost), incl. big upsets?
  2. How often does the DRAFT flip the pick away from the team-strength
     favorite, and are those flips smart?
  3. How much can a draft move the probability at all?

Run from repo root:  python model/upset_study.py
"""
import sys

import numpy as np

from train_model import (FEATURES, TEST_YEAR, build_features, fit_models,
                         load_counters, load_matches, predict_ens)

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# features that exist only once champions are locked
DRAFT_IDX = [FEATURES.index(f) for f in
             ("champ_wr_diff", "synergy_diff", "counter_score",
              "comfort_diff", "champ_exp_diff")]


def main():
    print("Loading data...")
    games = load_matches()
    counters, _ = load_counters()
    print("Building point-in-time features...")
    X, y, _ = build_features(games, counters, region_aware=True)
    yrs = np.array([g["year"] for g in games])
    tr, te = yrs < TEST_YEAR, yrs >= TEST_YEAR

    sc, lr, gb = fit_models(X[tr], y[tr], yrs[tr])
    _, _, p_full = predict_ens(sc, lr, gb, X[te])

    X_team = X[te].copy()
    X_team[:, DRAFT_IDX] = 0.0          # what the model says pre-draft
    _, _, p_team = predict_ens(sc, lr, gb, X_team)

    yt = y[te]
    n = len(yt)
    fav_won = (p_full > 0.5) == (yt == 1)
    fav_p = np.maximum(p_full, 1 - p_full)

    print(f"\n1) UPSETS IN {TEST_YEAR} (upset = the model's favorite lost)")
    print("-" * 64)
    print(f"   games: {n}   upsets: {(~fav_won).sum()} "
          f"({(~fav_won).mean():.1%})")
    for cut in (0.60, 0.70, 0.80, 0.90):
        m = fav_p >= cut
        if m.sum():
            print(f"   favorite >= {cut:.0%}: {m.sum():>5} games, "
                  f"{(~fav_won[m]).sum():>4} upsets "
                  f"({(~fav_won[m]).mean():.1%})")

    team_fav_blue = p_team > 0.5
    full_fav_blue = p_full > 0.5
    flip = team_fav_blue != full_fav_blue
    team_fav_won = team_fav_blue == (yt == 1)

    print(f"\n2) DOES THE DRAFT EVER FLIP THE PICK? (team-strength favorite")
    print("   vs final pick after the draft is added)")
    print("-" * 64)
    print(f"   picks flipped by the draft: {flip.sum()} of {n} "
          f"({flip.mean():.1%})")
    if flip.sum():
        print(f"   in flipped games: team-strength favorite won "
              f"{team_fav_won[flip].mean():.1%}, the draft-flipped pick won "
              f"{fav_won[flip].mean():.1%}")
        strong = flip & (np.maximum(p_team, 1 - p_team) >= 0.60)
        print(f"   flips against a >=60% team favorite: {strong.sum()} "
              f"(flip won {fav_won[strong].mean():.1%})"
              if strong.sum() else
              "   flips against a >=60% team favorite: 0")

    move = np.abs(p_full - p_team)
    print(f"\n3) HOW MUCH DOES THE DRAFT MOVE THE PROBABILITY?")
    print("-" * 64)
    for q in (50, 75, 90, 99):
        print(f"   p{q}: {np.percentile(move, q):.1%}")
    print(f"   max: {move.max():.1%}")

    big = (np.maximum(p_team, 1 - p_team) >= 0.70) & ~team_fav_won
    print(f"\n4) BIG UPSETS (team favorite was >=70% pre-draft and LOST): "
          f"{big.sum()}")
    print("-" * 64)
    if big.sum():
        toward = np.where(team_fav_blue[big], p_full[big] - p_team[big],
                          p_team[big] - p_full[big])
        print(f"   games where the draft nudged toward the underdog: "
              f"{(toward < 0).mean():.1%}")
        print(f"   mean nudge: {toward.mean():+.2%} "
              f"(negative = toward the eventual winner)")
        print(f"   big upsets the final model actually called: "
              f"{fav_won[big].sum()} of {big.sum()}")

    print("\nInterpretation: a calibrated model 'predicts an upset' only when")
    print("the draft evidence is strong enough to push the underdog past 50%.")
    print("Section 3 shows the draft's maximum leverage; a >=70% team gap is")
    print("usually bigger than any draft edge, so 0 upset picks on a small")
    print("slate of games is expected behavior, not a bug.")


if __name__ == "__main__":
    main()
