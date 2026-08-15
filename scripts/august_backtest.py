"""August blind test: train on everything before 2026-08-01, predict August.

Reports how often each bar's favored team actually won - the draft-only bar,
the draft+team bar, when they agree/disagree, and the draft bar sliced by
confidence (the 55%+ question).

Run:  python scripts/august_backtest.py
"""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, "model")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from train_model import (load_matches, load_counters, build_features,
                         fit_models, predict_ens, N_DRAFT)

CUT = pd.Timestamp("2026-08-01")


def main():
    games = load_matches()
    counters, _ = load_counters()
    X, y, _ = build_features(games, counters, region_aware=True)
    dates = np.array([g["date"] for g in games])
    yrs = np.array([g["year"] for g in games])
    tr, te = dates < CUT, dates >= CUT

    cols = list(range(N_DRAFT))
    sc, lr, gb = fit_models(X[tr], y[tr], yrs[tr])
    _, _, p_full = predict_ens(sc, lr, gb, X[te])
    scd, lrd, gbd = fit_models(X[tr], y[tr], yrs[tr], cols=cols)
    _, _, p_draft = predict_ens(scd, lrd, gbd, X[te], cols=cols)

    yte = y[te].astype(bool)
    full_blue = p_full > 0.5
    draft_blue = p_draft > 0.5
    agree = full_blue == draft_blue
    tot = len(yte)
    conf_d = np.abs(p_draft - 0.5) + 0.5   # draft bar shown to the user
    conf_f = np.abs(p_full - 0.5) + 0.5

    def line(label, mask, pick):
        n = int(mask.sum())
        if not n:
            print(f"  {label:<46} (none)")
            return
        correct = int((pick[mask] == yte[mask]).sum())
        print(f"  {label:<46} {correct:>4}/{n:<5} = {100*correct/n:>5.1f}%")

    aug_dates = dates[te]
    print(f"train: {int(tr.sum())} games through {pd.Timestamp(dates[tr].max())}")
    print(f"test:  {tot} games, {pd.Timestamp(aug_dates.min())} "
          f"-> {pd.Timestamp(aug_dates.max())}")
    print(f"bars agreed on {int(agree.sum())}/{tot} ({100*agree.mean():.0f}%), "
          f"disagreed on {int((~agree).sum())}\n")

    allm = np.ones(tot, bool)
    print("WIN RATE OF THE FAVORED TEAM (August games)")
    print("-" * 64)
    line("draft bar only (every game)", allm, draft_blue)
    line("draft + team bar (every game)", allm, full_blue)
    line("BOTH bars favor the same team", agree, full_blue)
    print()
    print("  when the bars DISAGREE, who was right:")
    line("draft+team bar's pick", ~agree, full_blue)
    line("draft-only bar's pick", ~agree, draft_blue)

    print("\nDRAFT BAR BY CONFIDENCE")
    print("-" * 64)
    line("draft bar 55%+", conf_d >= 0.55, draft_blue)
    line("draft bar under 55%", conf_d < 0.55, draft_blue)
    print()
    for lo, hi in ((0.50, 0.55), (0.55, 0.60), (0.60, 0.65), (0.65, 1.01)):
        m = (conf_d >= lo) & (conf_d < hi)
        line(f"draft bar {100*lo:.0f}-{100*hi:.0f}%", m, draft_blue)

    print("\nDRAFT BAR 55%+ COMBINED WITH THE TEAM BAR")
    print("-" * 64)
    line("draft 55%+ AND both bars agree", (conf_d >= 0.55) & agree, draft_blue)
    line("draft 55%+ AND bars disagree", (conf_d >= 0.55) & ~agree, draft_blue)
    line("draft 55%+ and team bar 55%+, agreeing",
         (conf_d >= 0.55) & (conf_f >= 0.55) & agree, full_blue)

    print("\nDRAFT + TEAM BAR BY CONFIDENCE (reference)")
    print("-" * 64)
    for lo, hi in ((0.50, 0.55), (0.55, 0.60), (0.60, 0.65), (0.65, 1.01)):
        m = (conf_f >= lo) & (conf_f < hi)
        line(f"draft+team bar {100*lo:.0f}-{100*hi:.0f}%", m, full_blue)

    try:
        from sklearn.metrics import roc_auc_score, log_loss
        print("\nMETRICS ON AUGUST")
        print("-" * 64)
        for lab, p in (("draft only ", p_draft), ("draft+team ", p_full)):
            print(f"  {lab} AUC={roc_auc_score(yte, p):.3f}  "
                  f"acc={((p>0.5)==yte).mean():.3f}  "
                  f"logloss={log_loss(yte, p):.3f}")
    except Exception as e:
        print(f"  (metrics unavailable: {e})")


if __name__ == "__main__":
    main()
