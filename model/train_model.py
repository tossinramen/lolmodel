"""
Draft win-probability model for League of Legends pro play.
Run from the LOLMODEL root:  python model/train_model.py

Trains THREE models and compares them on a 2026 holdout:
  1. Logistic Regression   (the "old" interpretable model)
  2. HistGradientBoosting  (sklearn's built-in GBM)
  3. LightGBM              (pip install lightgbm)

Produces model/artifacts/:
  champ_stats.json, synergy.json, counters.json, teams.json (2026 only),
  rosters.json (2026 lineups per role), roles.json, year_stats.json,
  lr_model.json, gbm.joblib, lgbm.joblib, feature_report.txt

DESIGN RULES
- Only draft-time information is used. Nothing from inside the predicted
  game (gold/kills/etc.) - that would be leakage.
- Champion winrates / synergies / team strength come from TRAIN years only;
  the most recent year is a genuine time-based test set.
"""

import glob
import json
import os
import re
import sys
from collections import defaultdict
from itertools import combinations

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, log_loss, roc_auc_score
from sklearn.preprocessing import StandardScaler

try:
    import lightgbm as lgb
    HAS_LGBM = True
except ImportError:
    HAS_LGBM = False
    print("WARNING: lightgbm not installed - run `pip install lightgbm` "
          "to include it in the comparison.")

DATA_DIR = "data"
OUT_DIR = os.path.join("model", "artifacts")
TEST_YEAR = 2026
SMOOTH_GAMES = 25
MIN_PAIR_GAMES = 8
ROLES = ["top", "jng", "mid", "bot", "sup"]

ALIASES = {"nunuwillump": "nunu", "wukong": "monkeyking",
           "renataglasc": "renata"}

def norm(name):
    if not isinstance(name, str):
        return ""
    key = re.sub(r"[^a-z]", "", name.lower())
    return ALIASES.get(key, key)

def pct(x):
    if pd.isna(x):
        return np.nan
    s = str(x).replace("%", "").strip()
    try:
        v = float(s)
    except ValueError:
        return np.nan
    return v / 100 if v > 1.5 else v

def smooth(wins, games, prior=0.5, k=SMOOTH_GAMES):
    return (wins + prior * k) / (games + k)

# ---------------------------------------------------------------- load matches

def load_matches():
    files = sorted(glob.glob(os.path.join(DATA_DIR, "lol_data_*.csv")))
    if not files:
        sys.exit(f"No match files found in {DATA_DIR}/ - run from LOLMODEL root.")
    games = []
    for f in files:
        print(f"  reading {f}")
        df = pd.read_csv(f, low_memory=False)
        for _, row in df.iterrows():
            g = {"gameid": row.get("gameid"), "year": int(row["year"]),
                 "patch": row.get("patch"), "blue": {}, "red": {},
                 "blue_team": None, "red_team": None, "blue_win": None}
            ok = True
            for i in range(1, 11):
                side = str(row.get(f"player{i}_side", "")).lower()
                posn = str(row.get(f"player{i}_position", "")).lower()
                champ = norm(row.get(f"player{i}_champion"))
                if side not in ("blue", "red") or posn not in ROLES or not champ:
                    ok = False
                    break
                g[side][posn] = {"champ": champ,
                                 "player": str(row.get(f"player{i}_playername", ""))}
                g[f"{side}_team"] = row.get(f"player{i}_teamname")
                if side == "blue":
                    g["blue_win"] = int(row.get(f"player{i}_result", 0))
            if ok and len(g["blue"]) == 5 and len(g["red"]) == 5:
                games.append(g)
    games.sort(key=lambda g: (g["year"], str(g["patch"]), str(g["gameid"])))
    print(f"  loaded {len(games)} complete games")
    return games

# ---------------------------------------------------------------- lookup tables

def build_champ_tables(train_games):
    wins, cnt = defaultdict(float), defaultdict(int)
    pair_w, pair_n = defaultdict(float), defaultdict(int)
    role_cnt = defaultdict(lambda: defaultdict(int))
    n_games = len(train_games)

    for g in train_games:
        for side, win in (("blue", g["blue_win"]), ("red", 1 - g["blue_win"])):
            champs = []
            for r, info in g[side].items():
                c = info["champ"]
                champs.append(c)
                wins[c] += win
                cnt[c] += 1
                role_cnt[c][r] += 1
            for a, b in combinations(sorted(champs), 2):
                pair_w[(a, b)] += win
                pair_n[(a, b)] += 1

    champ_wr = {c: smooth(wins[c], cnt[c]) for c in cnt}
    champ_presence = {c: cnt[c] / (2 * n_games) for c in cnt}
    synergy = {f"{a}|{b}": smooth(pair_w[(a, b)], pair_n[(a, b)])
               for (a, b) in pair_n if pair_n[(a, b)] >= MIN_PAIR_GAMES}
    roles = {c: max(rc, key=rc.get) for c, rc in role_cnt.items()}
    return champ_wr, champ_presence, synergy, roles, cnt

def build_team_wr(games):
    """Expanding, time-ordered winrate per team BEFORE each game."""
    w, n = defaultdict(float), defaultdict(int)
    per_game = []
    for g in games:
        bt, rt = g["blue_team"], g["red_team"]
        per_game.append((smooth(w[bt], n[bt], k=10), smooth(w[rt], n[rt], k=10)))
        w[bt] += g["blue_win"]; n[bt] += 1
        w[rt] += 1 - g["blue_win"]; n[rt] += 1
    final = {t: smooth(w[t], n[t], k=10) for t in n}
    return per_game, final

def build_rosters(games, year=TEST_YEAR):
    """Latest lineup per role for each team that played in `year`.
    Games are chronologically sorted, so later games overwrite earlier ones."""
    rosters = {}
    for g in games:
        if g["year"] != year:
            continue
        for side in ("blue", "red"):
            team = g[f"{side}_team"]
            if not isinstance(team, str):
                continue
            rosters.setdefault(team, {})
            for r, info in g[side].items():
                rosters[team][r] = info["player"]
    return {t: [d.get(r, "") for r in ROLES] for t, d in rosters.items()}

def load_counters():
    out = {}
    for fname in ("ugg_counters.csv", "champion_counters.csv"):
        path = os.path.join(DATA_DIR, fname)
        if not os.path.exists(path):
            continue
        df = pd.read_csv(path)
        for _, r in df.iterrows():
            a, b = norm(r["Champion"]), norm(r["Matchup"])
            wr = pct(r["WinRate"])
            m = float(str(r.get("Matches", 0) or 0).replace(",", ""))
            if a and b and not pd.isna(wr) and m >= 20:
                out[f"{a}|{b}"] = wr
        print(f"  counters: {len(out)} matchups from {fname}")
        break
    return out

def load_champ_year_stats():
    stats = defaultdict(dict)
    for f in glob.glob(os.path.join(DATA_DIR, "lol_champions_*_cleaned.csv")):
        year = int(re.search(r"(\d{4})", f).group(1))
        df = pd.read_csv(f)
        for _, r in df.iterrows():
            c = norm(r["Champion"])
            stats[year][c] = {
                "prio": pct(r.get("PrioScore")),
                "wr": pct(r.get("Winrate")),
                "gd15": pd.to_numeric(r.get("GD@15"), errors="coerce"),
                "xpd15": pd.to_numeric(r.get("XPD@15"), errors="coerce"),
            }
    return stats

def load_player_comfort():
    path = os.path.join(DATA_DIR, "player_champions.csv")
    comfort = {}
    if not os.path.exists(path):
        return comfort
    df = pd.read_csv(path)
    for _, r in df.iterrows():
        p, c = str(r["Player"]).strip().lower(), norm(r["Champion"])
        wr, g = pct(r["Win Rate"]), float(r.get("Games", 0) or 0)
        if p and c and not pd.isna(wr):
            comfort[f"{p}|{c}"] = smooth(wr * g, g, k=15)
    return comfort

# ---------------------------------------------------------------- features

FEATURES = [
    "champ_wr_diff", "presence_diff", "synergy_diff", "counter_score",
    "prio_diff", "gd15_diff", "team_wr_diff", "comfort_diff",
]

def featurize(g, T, team_wr_pair=None):
    def side_vals(side):
        champs = {r: g[side][r]["champ"] for r in g[side]}
        wr = np.mean([T["champ_wr"].get(c, 0.5) for c in champs.values()])
        pres = np.mean([T["presence"].get(c, 0.0) for c in champs.values()])
        pairs = [T["synergy"].get(f"{a}|{b}", 0.5)
                 for a, b in combinations(sorted(champs.values()), 2)]
        syn = np.mean(pairs)
        ys = T["year_stats"].get(g["year"], {})
        prio = np.nanmean([ys.get(c, {}).get("prio", np.nan) for c in champs.values()])
        gd15 = np.nanmean([ys.get(c, {}).get("gd15", np.nan) for c in champs.values()])
        comf = np.mean([T["comfort"].get(
            f"{g[side][r]['player'].strip().lower()}|{champs[r]}", 0.5)
            for r in champs])
        return wr, pres, syn, prio, gd15, comf

    bwr, bpres, bsyn, bprio, bgd, bcomf = side_vals("blue")
    rwr, rpres, rsyn, rprio, rgd, rcomf = side_vals("red")

    cs = []
    for r in ROLES:
        if r in g["blue"] and r in g["red"]:
            a, b = g["blue"][r]["champ"], g["red"][r]["champ"]
            if f"{a}|{b}" in T["counters"]:
                cs.append(T["counters"][f"{a}|{b}"] - 0.5)
            elif f"{b}|{a}" in T["counters"]:
                cs.append(0.5 - T["counters"][f"{b}|{a}"])
    counter_score = np.mean(cs) if cs else 0.0

    if team_wr_pair:
        team_diff = team_wr_pair[0] - team_wr_pair[1]
    else:
        team_diff = (T["teams"].get(g["blue_team"], 0.5)
                     - T["teams"].get(g["red_team"], 0.5))

    return [bwr - rwr, bpres - rpres, bsyn - rsyn, counter_score,
            np.nan_to_num(bprio - rprio), np.nan_to_num(bgd - rgd) / 100.0,
            team_diff, bcomf - rcomf]

# ---------------------------------------------------------------- main

def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    print("Loading data...")
    games = load_matches()
    counters = load_counters()
    year_stats = load_champ_year_stats()
    comfort = load_player_comfort()

    train = [g for g in games if g["year"] < TEST_YEAR]
    test = [g for g in games if g["year"] >= TEST_YEAR]
    print(f"  train: {len(train)} games (<{TEST_YEAR}), test: {len(test)} games")

    champ_wr, presence, synergy, roles, champ_cnt = build_champ_tables(train)
    team_wr_seq, team_wr_final = build_team_wr(games)
    rosters = build_rosters(games)

    T = {"champ_wr": champ_wr, "presence": presence, "synergy": synergy,
         "counters": counters, "year_stats": year_stats, "comfort": comfort,
         "teams": team_wr_final}

    X, y, Xt, yt = [], [], [], []
    for g, tw in zip(games, team_wr_seq):
        row = featurize(g, T, team_wr_pair=tw)
        if g["year"] < TEST_YEAR:
            X.append(row); y.append(g["blue_win"])
        else:
            Xt.append(row); yt.append(g["blue_win"])
    X, y, Xt, yt = map(np.asarray, (X, y, Xt, yt))

    # ---------------- train all three models
    scaler = StandardScaler().fit(X)
    lr = LogisticRegression(C=1.0, max_iter=2000).fit(scaler.transform(X), y)
    gbm = HistGradientBoostingClassifier(
        max_depth=3, learning_rate=0.05, max_iter=400,
        validation_fraction=0.15, random_state=42).fit(X, y)

    lgbm = None
    if HAS_LGBM:
        # time-aware early stopping: last 15% of train as validation
        cut = int(len(X) * 0.85)
        lgbm = lgb.LGBMClassifier(
            n_estimators=1500, learning_rate=0.03, num_leaves=15,
            max_depth=4, subsample=0.8, colsample_bytree=0.9,
            reg_lambda=1.0, random_state=42, verbose=-1)
        lgbm.fit(X[:cut], y[:cut], eval_set=[(X[cut:], y[cut:])],
                 callbacks=[lgb.early_stopping(100, verbose=False)])

    # ---------------- evaluation report
    lines = []
    lines.append("=" * 70)
    lines.append("DRAFT WIN-PROBABILITY - MODEL COMPARISON & FEATURE REPORT")
    lines.append(f"Train: years < {TEST_YEAR} ({len(y)} games)   "
                 f"Test: {TEST_YEAR} ({len(yt)} games)")
    lines.append(f"Blue-side base winrate in train: {y.mean():.3f}")
    lines.append("=" * 70)
    lines.append("")
    lines.append("MODEL COMPARISON (higher AUC/acc better, lower logloss better)")
    lines.append("-" * 70)

    def scores(p):
        return (roc_auc_score(yt, p), accuracy_score(yt, p > 0.5),
                log_loss(yt, p))

    model_probs = {}
    if len(yt) > 0:
        model_probs["LogReg (old)"] = lr.predict_proba(
            scaler.transform(Xt))[:, 1]
        model_probs["HistGBM"] = gbm.predict_proba(Xt)[:, 1]
        if lgbm is not None:
            model_probs["LightGBM"] = lgbm.predict_proba(Xt)[:, 1]
        for name, p in model_probs.items():
            auc, acc, ll = scores(p)
            lines.append(f"  {name:<14} AUC={auc:.3f}  acc={acc:.3f}  "
                         f"logloss={ll:.3f}")
        best_name = max(model_probs, key=lambda k: scores(model_probs[k])[0])
        lines.append(f"  -> Best on 2026 holdout: {best_name}")
    lines.append("")

    # ---------------- feature importance (sorted high -> low)
    imp_model = lgbm if lgbm is not None else gbm
    if len(yt) > 50:
        perm = permutation_importance(imp_model, Xt, yt, n_repeats=30,
                                      scoring="roc_auc", random_state=42)
    else:
        perm = permutation_importance(imp_model, X, y, n_repeats=10,
                                      scoring="roc_auc", random_state=42)
    coefs = lr.coef_[0]
    gain = (lgbm.booster_.feature_importance("gain")
            if lgbm is not None else np.zeros(len(FEATURES)))
    gain = gain / (gain.sum() or 1)

    order = np.argsort(-perm.importances_mean)
    lines.append("FEATURE IMPORTANCE - sorted highest to lowest")
    lines.append("(perm = AUC lost when the feature is shuffled on the 2026")
    lines.append(" test set; NEGATIVE perm means the feature actively HURTS)")
    lines.append("-" * 70)
    lines.append(f"  {'feature':<16}{'perm_imp':>10}{'+/-':>8}"
                 f"{'lgbm_gain%':>12}{'lr_coef':>10}")
    for i in order:
        lines.append(f"  {FEATURES[i]:<16}{perm.importances_mean[i]:>10.4f}"
                     f"{perm.importances_std[i]:>8.4f}"
                     f"{100*gain[i]:>11.1f}%{coefs[i]:>10.3f}")
    lines.append("")

    keep = [FEATURES[i] for i in order
            if perm.importances_mean[i] - perm.importances_std[i] > 0]
    drop = [FEATURES[i] for i in order if perm.importances_mean[i] < 0]
    weak = [FEATURES[i] for i in order
            if FEATURES[i] not in keep and FEATURES[i] not in drop]
    lines.append(f"KEEP (clearly useful):        {', '.join(keep) or 'none'}")
    lines.append(f"WEAK (noise, low impact):     {', '.join(weak) or 'none'}")
    lines.append(f"REMOVE (negative impact):     {', '.join(drop) or 'none'}")
    lines.append("")
    lines.append("DATA WORTH ADDING")
    lines.append("-" * 70)
    lines.append(" 1. Patch-level champion stats (season averages hide meta shifts)")
    lines.append(" 2. Elo/Glicko team ratings instead of raw rolling winrate")
    lines.append(" 3. Champion class composition (AD/AP split, engage, frontline)")
    lines.append(" 4. Per-patch solo-queue winrates as priors for rare pro picks")
    lines.append(" 5. Best-of series context (game number, side selection)")

    report_txt = "\n".join(lines)
    print("\n" + report_txt)
    with open(os.path.join(OUT_DIR, "feature_report.txt"), "w") as f:
        f.write(report_txt)

    # ---------------- export artifacts
    teams_2026 = {t: team_wr_final.get(t, 0.5) for t in rosters}
    json.dump({"champ_wr": champ_wr, "presence": presence,
               "counts": champ_cnt},
              open(os.path.join(OUT_DIR, "champ_stats.json"), "w"))
    json.dump(synergy, open(os.path.join(OUT_DIR, "synergy.json"), "w"))
    json.dump(counters, open(os.path.join(OUT_DIR, "counters.json"), "w"))
    json.dump(teams_2026, open(os.path.join(OUT_DIR, "teams.json"), "w"))
    json.dump(rosters, open(os.path.join(OUT_DIR, "rosters.json"), "w"))
    json.dump(roles, open(os.path.join(OUT_DIR, "roles.json"), "w"))
    latest = max(year_stats) if year_stats else None
    json.dump({"year": latest, "stats": {
        c: {k: (None if pd.isna(v) else v) for k, v in d.items()}
        for c, d in year_stats.get(latest, {}).items()}},
        open(os.path.join(OUT_DIR, "year_stats.json"), "w"))
    json.dump({"features": FEATURES,
               "coef": lr.coef_[0].tolist(),
               "intercept": float(lr.intercept_[0]),
               "scaler_mean": scaler.mean_.tolist(),
               "scaler_scale": scaler.scale_.tolist()},
              open(os.path.join(OUT_DIR, "lr_model.json"), "w"))
    joblib.dump(gbm, os.path.join(OUT_DIR, "gbm.joblib"))
    if lgbm is not None:
        joblib.dump(lgbm, os.path.join(OUT_DIR, "lgbm.joblib"))
    print(f"\nArtifacts written to {OUT_DIR}/")

if __name__ == "__main__":
    main()