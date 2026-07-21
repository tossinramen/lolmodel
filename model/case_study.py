"""Case study: how accurate is the model on its three prediction targets
(moneyline win-prob, side kills, game length), comparing DRAFT-ONLY vs
DRAFT+TEAM feature sets, broken out by MAJOR vs MINOR leagues.

Same point-in-time, train<2026 / test-on-2026 methodology as the training
scripts. Reuses build_features / fit_models / predict_ens from train_model
and build / load_pace_games / make_reg from train_projections so the numbers
match the deployed models. Writes model/artifacts/case_study.json.

Run from repo root:  python model/case_study.py
"""
import json
import os
import sys

import numpy as np
from sklearn.metrics import accuracy_score, log_loss, roc_auc_score

sys.path.insert(0, os.path.dirname(__file__))

from train_model import (
    FEATURES, N_DRAFT, TEST_YEAR, OUT_DIR,
    build_features, fit_models, predict_ens, load_matches, load_counters,
)
from train_projections import (
    KILL_FEATURES, LEN_FEATURES, load_pace_games, build, make_reg,
)

# Riot tier-1 regional leagues + international majors present in the data.
MAJOR = {"LCK", "LPL", "LEC", "LCS", "LCP", "MSI", "EWC"}


def bucket(league):
    return "major" if str(league).strip().upper() in MAJOR else "minor"


def brier(y, p):
    return float(np.mean((p - y) ** 2))


def clf_metrics(y, p):
    y = np.asarray(y, dtype=float)
    p = np.asarray(p, dtype=float)
    out = {"n": int(len(y)), "acc": float(accuracy_score(y, p > 0.5)),
           "brier": brier(y, p), "logloss": float(log_loss(y, p, labels=[0, 1]))}
    # AUC undefined if a split is single-class
    out["auc"] = float(roc_auc_score(y, p)) if len(np.unique(y)) > 1 else None
    # baseline = predict the split's base rate for everyone
    base = float(np.mean(y))
    pb = np.full_like(p, base)
    out["base_rate"] = base
    out["base_acc"] = float(accuracy_score(y, pb > 0.5))
    out["base_brier"] = brier(y, pb)
    # Brier skill score vs base rate: 1 - model/base (higher = better)
    out["skill"] = 1.0 - out["brier"] / out["base_brier"] if out["base_brier"] else 0.0
    return out


def reg_metrics(y, p, base):
    y = np.asarray(y, dtype=float)
    p = np.asarray(p, dtype=float)
    base = np.asarray(base, dtype=float)
    mae = float(np.mean(np.abs(p - y)))
    base_mae = float(np.mean(np.abs(base - y)))
    return {"n": int(len(y)), "mae": mae, "rmse": float(np.sqrt(np.mean((p - y) ** 2))),
            "base_mae": base_mae, "actual_mean": float(np.mean(y)),
            # skill = fraction of baseline error removed (higher = better)
            "skill": 1.0 - mae / base_mae if base_mae else 0.0}


def split_eval(fn, y, pred, extra, buckets):
    """Apply metric fn(y[m], pred[m], extra[m]) over all / major / minor masks."""
    b = np.asarray(buckets)
    res = {}
    for name, m in (("all", np.ones(len(b), bool)),
                    ("major", b == "major"), ("minor", b == "minor")):
        if m.sum() == 0:
            continue
        if extra is None:
            res[name] = fn(np.asarray(y)[m], np.asarray(pred)[m])
        else:
            res[name] = fn(np.asarray(y)[m], np.asarray(pred)[m], np.asarray(extra)[m])
    return res


def main():
    report = {"test_year": TEST_YEAR, "major_leagues": sorted(MAJOR)}

    # ============ MONEYLINE (win probability) ============
    print("Loading match data for moneyline...")
    games = load_matches()
    counters, _ = load_counters()
    X, y, _ = build_features(games, counters, region_aware=True)
    yrs = np.array([g["year"] for g in games])
    leagues = np.array([g["league"] for g in games])
    tr, te = yrs < TEST_YEAR, yrs >= TEST_YEAR
    buckets_ml = np.array([bucket(l) for l in leagues[te]])

    draft_cols = list(range(N_DRAFT))
    # draft+team
    sc, lr, gb = fit_models(X[tr], y[tr], yrs[tr])
    _, _, p_full = predict_ens(sc, lr, gb, X[te])
    # draft only
    scd, lrd, gbd = fit_models(X[tr], y[tr], yrs[tr], cols=draft_cols)
    _, _, p_draft = predict_ens(scd, lrd, gbd, X[te], cols=draft_cols)

    report["moneyline"] = {
        "draft": split_eval(clf_metrics, y[te], p_draft, None, buckets_ml),
        "draft_team": split_eval(clf_metrics, y[te], p_full, None, buckets_ml),
        "draft_features": [FEATURES[i] for i in draft_cols],
        "team_features": [FEATURES[i] for i in range(N_DRAFT, len(FEATURES))],
    }
    print(f"  moneyline: {te.sum()} test games "
          f"({(buckets_ml=='major').sum()} major / {(buckets_ml=='minor').sum()} minor)")

    # ============ KILLS + LENGTH (projections) ============
    print("Loading pace data for kills/length...")
    pgames = load_pace_games()
    Xk, yk, Xl, yl, years_k, _ = build(pgames)
    years_l = years_k[::2]
    # leagues aligned to build()'s row order: 2 kill-rows/game, 1 len-row/game
    lg_k = np.array([bucket(g["league"]) for g in pgames for _ in (0, 1)])
    lg_l = np.array([bucket(g["league"]) for g in pgames])

    trk, tek = years_k < TEST_YEAR, years_k >= TEST_YEAR
    trl, tel = years_l < TEST_YEAR, years_l >= TEST_YEAR

    # ---- kills: draft-only = champ + league cols; draft+team = all ----
    k_draft_cols = [KILL_FEATURES.index(c) for c in
                    ("own_champ_k", "opp_champ_k", "league_k", "is_blue")]
    base_k = Xk[tek][:, KILL_FEATURES.index("league_k")] / 2.0

    def fit_pred(Xtr, ytr, Xte, cols=None):
        m = make_reg()
        m.fit(Xtr[:, cols] if cols else Xtr, ytr)
        return m.predict(Xte[:, cols] if cols else Xte)

    pk_full = fit_pred(Xk[trk], yk[trk], Xk[tek])
    pk_draft = fit_pred(Xk[trk], yk[trk], Xk[tek], cols=k_draft_cols)

    report["kills"] = {
        "draft": split_eval(reg_metrics, yk[tek], pk_draft, base_k, lg_k[tek]),
        "draft_team": split_eval(reg_metrics, yk[tek], pk_full, base_k, lg_k[tek]),
        "unit": "kills per side",
    }

    # ---- length: draft-only = champ + league cols; draft+team = all ----
    l_draft_cols = [LEN_FEATURES.index(c) for c in
                    ("champ_len_b", "champ_len_r", "league_len")]
    base_l = Xl[tel][:, LEN_FEATURES.index("league_len")]

    pl_full = fit_pred(Xl[trl], yl[trl], Xl[tel])
    pl_draft = fit_pred(Xl[trl], yl[trl], Xl[tel], cols=l_draft_cols)

    report["length"] = {
        "draft": split_eval(reg_metrics, yl[tel], pl_draft, base_l, lg_l[tel]),
        "draft_team": split_eval(reg_metrics, yl[tel], pl_full, base_l, lg_l[tel]),
        "unit": "minutes",
    }
    print(f"  kills: {tek.sum()} side-rows | length: {tel.sum()} games")

    out = os.path.join(OUT_DIR, "case_study.json")
    json.dump(report, open(out, "w"), indent=2)
    print(f"\nWrote {out}")

    # quick console summary
    def line(tag, d):
        for split in ("all", "major", "minor"):
            if split in d:
                print(f"    {tag:<12}{split:<7}", d[split])
    print("\n=== MONEYLINE (win prob) ===")
    print("  DRAFT ONLY:"); line("acc/auc", report["moneyline"]["draft"])
    print("  DRAFT+TEAM:"); line("acc/auc", report["moneyline"]["draft_team"])
    print("=== KILLS (MAE per side) ===")
    print("  DRAFT ONLY:"); line("mae", report["kills"]["draft"])
    print("  DRAFT+TEAM:"); line("mae", report["kills"]["draft_team"])
    print("=== LENGTH (MAE min) ===")
    print("  DRAFT ONLY:"); line("mae", report["length"]["draft"])
    print("  DRAFT+TEAM:"); line("mae", report["length"]["draft_team"])


if __name__ == "__main__":
    main()
