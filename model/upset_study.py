"""Upset case study on the 2026 holdout.

Answers:
  1. How many upsets happened (model favorite lost), incl. big upsets?
  2. How often does the DRAFT flip the pick away from the team-strength
     favorite, and are those flips smart?
  3. How much can a draft move the probability at all?

Run from repo root:  python model/upset_study.py
"""
import csv
import sys

import numpy as np

from train_model import (FEATURES, TEST_YEAR, build_features, fit_models,
                         load_counters, load_matches, predict_ens)

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

EDGE_CSV = "draft_edge_2026.csv"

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

    dcols = [0, 1, 2]   # champ_wr, synergy, counter = the draft-only model
    sc_d, lr_d, gb_d = fit_models(X[tr], y[tr], yrs[tr], cols=dcols)
    _, _, p_draft = predict_ens(sc_d, lr_d, gb_d, X[te], cols=dcols)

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

    # ---- 5) draft edge toward the underdog vs upset rate ------------------
    te_games = [g for g, is_te in zip(games, te) if is_te]
    dog_blue = ~team_fav_blue                       # underdog side
    p_draft_dog = np.where(dog_blue, p_draft, 1 - p_draft)
    upset = ~team_fav_won

    print("\n5) DOES A DRAFT EDGE FOR THE UNDERDOG PREDICT UPSETS?")
    print("   (draft-only model's win prob FOR the team-strength underdog)")
    print("-" * 64)
    print(f"   {'draft edge':<14}{'games':>7}{'upset rate':>12}")
    edges = [(0.00, 0.45), (0.45, 0.50), (0.50, 0.52), (0.52, 0.55),
             (0.55, 0.60), (0.60, 1.01)]
    for lo, hi in edges:
        m = (p_draft_dog >= lo) & (p_draft_dog < hi)
        if m.sum():
            print(f"   {lo:.2f}-{min(hi, 1.0):.2f}     {m.sum():>7}"
                  f"{upset[m].mean():>11.1%}")
    print(f"   baseline upset rate (all games): {upset.mean():.1%}")

    # ---- CSV: every 2026 game sorted by underdog draft edge ---------------
    order = np.argsort(-p_draft_dog)
    with open(EDGE_CSV, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["date", "league", "blue_team", "red_team", "team_fav",
                    "team_fav_prob", "underdog", "draft_edge_underdog",
                    "final_pick", "final_fav_prob", "flipped_by_draft",
                    "winner", "upset"])
        for i in order:
            g = te_games[i]
            fav = g["blue_team"] if team_fav_blue[i] else g["red_team"]
            dog = g["red_team"] if team_fav_blue[i] else g["blue_team"]
            pick = g["blue_team"] if full_fav_blue[i] else g["red_team"]
            winner = g["blue_team"] if yt[i] == 1 else g["red_team"]
            w.writerow([str(g["date"].date()), g["league"], g["blue_team"],
                        g["red_team"], fav,
                        round(max(p_team[i], 1 - p_team[i]), 4), dog,
                        round(p_draft_dog[i], 4), pick,
                        round(max(p_full[i], 1 - p_full[i]), 4),
                        int(flip[i]), winner, int(upset[i])])
    print(f"\n   full sorted list written to {EDGE_CSV}")

    def show_rows(idx, label):
        print(f"\n   {label}")
        print(f"   {'date':<11}{'league':<7}{'underdog':<24}{'edge':>6}"
              f"{'teamfav%':>9}{'result':>8}")
        for i in idx:
            g = te_games[i]
            dog = g["red_team"] if team_fav_blue[i] else g["blue_team"]
            res = "UPSET" if upset[i] else "held"
            print(f"   {str(g['date'].date()):<11}{(g['league'] or '?'):<7}"
                  f"{dog[:23]:<24}{p_draft_dog[i]:>6.1%}"
                  f"{max(p_team[i], 1 - p_team[i]):>9.1%}{res:>8}")

    flips_sorted = [i for i in order if flip[i]][:15]
    show_rows(flips_sorted, "TOP DRAFT EDGES WHERE THE MODEL PICKED THE "
                            "UNDERDOG (flips):")
    missed = [i for i in order if not flip[i] and upset[i]][:15]
    show_rows(missed, "TOP UNDERDOG DRAFT EDGES WHERE THE MODEL STAYED ON "
                      "THE FAVORITE AND WAS WRONG:")

    print("\nInterpretation: a calibrated model 'predicts an upset' only when")
    print("the draft evidence is strong enough to push the underdog past 50%.")
    print("Section 3 shows the draft's maximum leverage; a >=70% team gap is")
    print("usually bigger than any draft edge, so 0 upset picks on a small")
    print("slate of games is expected behavior, not a bug.")


if __name__ == "__main__":
    main()
