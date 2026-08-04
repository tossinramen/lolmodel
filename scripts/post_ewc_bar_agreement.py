"""Post-EWC: does it matter when the two bars (draft-only vs draft+team) agree?

Same blind split as post_ewc_backtest.py - train through the last EWC game,
predict everything after. Splits the post-EWC games by whether the draft-only
bar and the draft+team bar favored the same side.

Run:  python scripts/post_ewc_bar_agreement.py
"""
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, "model")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from train_model import (load_matches, load_counters, build_features,
                         fit_models, predict_ens, N_DRAFT)

CSV = "data/lol_data_2026_cleaned.csv"


def main():
    d = pd.read_csv(CSV, usecols=["league", "date"], low_memory=False)
    lg = d["league"].astype(str).str.strip().str.upper()
    cut = pd.Timestamp(d.loc[lg == "EWC", "date"].max())

    games = load_matches()
    counters, _ = load_counters()
    X, y, _ = build_features(games, counters, region_aware=True)
    dates = np.array([g["date"] for g in games])
    yrs = np.array([g["year"] for g in games])
    tr, te = dates <= cut, dates > cut

    cols = list(range(N_DRAFT))
    sc, lr, gb = fit_models(X[tr], y[tr], yrs[tr])
    _, _, p_full = predict_ens(sc, lr, gb, X[te])
    scd, lrd, gbd = fit_models(X[tr], y[tr], yrs[tr], cols=cols)
    _, _, p_draft = predict_ens(scd, lrd, gbd, X[te], cols=cols)

    yte = y[te].astype(bool)
    full_blue = p_full > 0.5
    draft_blue = p_draft > 0.5
    agree = full_blue == draft_blue

    def line(label, mask, pick):
        n = int(mask.sum())
        if not n:
            print(f"  {label:<44} (none)")
            return
        correct = int((pick[mask] == yte[mask]).sum())
        print(f"  {label:<44} {correct:>4}/{n:<5} = {100*correct/n:>5.1f}%")

    tot = len(yte)
    print(f"EWC cutoff {cut} | post-EWC games: {tot}")
    print(f"bars agreed on {int(agree.sum())}/{tot} games "
          f"({100*agree.mean():.0f}%), disagreed on {int((~agree).sum())}\n")

    print("WIN RATE OF THE FAVORED TEAM")
    print("-" * 62)
    line("BOTH bars favor the same team", agree, full_blue)
    print()
    print("  when the bars DISAGREE, who was right:")
    line("draft+team bar's pick", ~agree, full_blue)
    line("draft-only bar's pick", ~agree, draft_blue)
    print()
    print("  baselines over all post-EWC games:")
    line("draft+team (every game)", np.ones(tot, bool), full_blue)
    line("draft-only (every game)", np.ones(tot, bool), draft_blue)

    # does agreement + confidence help further?
    print("\n  agreement split by draft+team confidence:")
    conf = np.abs(p_full - 0.5)
    for lo, hi, lab in ((0.0, 0.05, "coin-flip  (50-55%)"),
                        (0.05, 0.15, "moderate   (55-65%)"),
                        (0.15, 0.50, "confident  (65%+)")):
        m = agree & (conf >= lo) & (conf < hi)
        line(f"both agree, {lab}", m, full_blue)


if __name__ == "__main__":
    main()
