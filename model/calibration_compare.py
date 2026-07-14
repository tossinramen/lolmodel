"""Side-by-side calibration: draft-only vs draft+team (the 'with team
strength' bar on the draft page) on 2026, with MSI and LCK Rounds 1-2
subsets. Also exports every 2026 game where the full model gave the
favorite >= 80% to high_confidence_2026.csv.

Run from repo root:  python model/calibration_compare.py
"""
import csv
import os
import sys

import numpy as np
import pandas as pd
from sklearn.metrics import log_loss, roc_auc_score

from train_model import (TEST_YEAR, build_features, fit_models,
                         load_counters, load_matches, predict_ens)

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

N_DRAFT = 3
OUT_CSV = "high_confidence_2026.csv"
BUCKETS = [0.50, 0.55, 0.60, 0.65, 0.70, 0.80, 1.001]


def load_splits():
    df = pd.read_csv(os.path.join("data", f"lol_data_{TEST_YEAR}_cleaned.csv"),
                     usecols=["gameid", "split"], low_memory=False)
    return {str(g): (s if isinstance(s, str) else "")
            for g, s in zip(df["gameid"], df["split"])}


def bucket_stats(p, yt):
    fav_p = np.maximum(p, 1 - p)
    fav_won = (p > 0.5) == (yt == 1)
    rows = []
    for lo, hi in zip(BUCKETS[:-1], BUCKETS[1:]):
        m = (fav_p >= lo) & (fav_p < hi)
        rows.append((int(m.sum()),
                     float(fav_p[m].mean()) if m.sum() else None,
                     float(fav_won[m].mean()) if m.sum() else None))
    return rows, fav_won


def fmt(v):
    return f"{v:>7.1%}" if v is not None else "      -"


def show(name, p_d, p_f, yt):
    print(f"\n{name}  ({len(yt)} games)")
    print(f"  {'':<12}{'--- DRAFT ONLY ---':^25}{'--- WITH TEAM ---':^25}")
    print(f"  {'bucket':<12}{'games':>6}{'pred':>8}{'actual':>8}"
          f"{'games':>9}{'pred':>8}{'actual':>8}")
    print("  " + "-" * 60)
    rows_d, won_d = bucket_stats(p_d, yt)
    rows_f, won_f = bucket_stats(p_f, yt)
    for (lo, hi), (nd, pd_, ad), (nf, pf_, af) in zip(
            zip(BUCKETS[:-1], BUCKETS[1:]), rows_d, rows_f):
        print(f"  {lo:.2f}-{min(hi, 1.0):.2f}   {nd:>6}{fmt(pd_)}{fmt(ad)}"
              f"{nf:>9}{fmt(pf_)}{fmt(af)}")
    print("  " + "-" * 60)
    for tag, p, won in (("draft only", p_d, won_d), ("with team", p_f, won_f)):
        try:
            auc = roc_auc_score(yt, p)
            ll = log_loss(yt, p, labels=[0, 1])
            print(f"  {tag:<12} favorite won {won.mean():.1%}   "
                  f"AUC={auc:.3f}   logloss={ll:.3f}")
        except ValueError:
            print(f"  {tag:<12} favorite won {won.mean():.1%}")


def main():
    print("Loading data...")
    games = load_matches()
    counters, _ = load_counters()
    print("Building point-in-time features...")
    X, y, _ = build_features(games, counters, region_aware=True)
    yrs = np.array([g["year"] for g in games])
    tr, te = yrs < TEST_YEAR, yrs >= TEST_YEAR

    sc_f, lr_f, gb_f = fit_models(X[tr], y[tr], yrs[tr])
    dcols = list(range(N_DRAFT))
    sc_d, lr_d, gb_d = fit_models(X[tr], y[tr], yrs[tr], cols=dcols)
    _, _, p_f = predict_ens(sc_f, lr_f, gb_f, X[te])
    _, _, p_d = predict_ens(sc_d, lr_d, gb_d, X[te], cols=dcols)
    yt = y[te]

    te_games = [g for g, is_te in zip(games, te) if is_te]
    splits = load_splits()
    leagues = np.array([g["league"] or "" for g in te_games])
    lck_r12 = np.array([lg == "LCK" and "ROUNDS 1-2" in
                        splits.get(g["gameid"], "").upper()
                        for g, lg in zip(te_games, leagues)])

    print("\n" + "=" * 66)
    print("DRAFT-ONLY vs WITH-TEAM CALIBRATION (2026 holdout, model trained")
    print("on <2026 only; probabilities are unshrunk, i.e. full-draft view)")
    print("=" * 66)
    show("ALL 2026 LEAGUES", p_d, p_f, yt)
    m = leagues == "MSI"
    show("MSI 2026", p_d[m], p_f[m], yt[m])
    show("LCK 2026 ROUNDS 1-2", p_d[lck_r12], p_f[lck_r12], yt[lck_r12])

    fav_p = np.maximum(p_f, 1 - p_f)
    hi = fav_p >= 0.80
    order = np.argsort(-fav_p)
    with open(OUT_CSV, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["date", "league", "split", "blue_team", "red_team",
                    "favorite", "withteam_fav_prob", "draftonly_fav_prob",
                    "favorite_won", "blue_win"])
        for i in order:
            if not hi[i]:
                continue
            g = te_games[i]
            fav_blue = p_f[i] > 0.5
            fav = g["blue_team"] if fav_blue else g["red_team"]
            pd_fav = p_d[i] if fav_blue else 1 - p_d[i]
            w.writerow([str(g["date"].date()), g["league"],
                        splits.get(g["gameid"], ""), g["blue_team"],
                        g["red_team"], fav, round(fav_p[i], 4),
                        round(pd_fav, 4),
                        int((p_f[i] > 0.5) == (yt[i] == 1)), int(yt[i])])
    n_hi = int(hi.sum())
    by_league = pd.Series(leagues[hi]).value_counts()
    print(f"\nWrote {OUT_CSV}: {n_hi} games where with-team favorite >= 80%")
    print("  by league:", dict(by_league.head(15)))


if __name__ == "__main__":
    main()
