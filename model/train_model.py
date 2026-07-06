"""
Draft win-probability model for League of Legends pro play.
Run from the LOLMODEL root:  python model/train_model.py

Reads:
  data/lol_data_{2023..2026}*.csv         (match history)
  data/lol_champions_{year}_cleaned.csv   (per-year champion meta stats)
  data/ugg_counters.csv                   (lane matchup / counter data)
  data/player_champions.csv               (player comfort picks)

Produces:
  model/artifacts/champ_stats.json   champion-level features per year
  model/artifacts/synergy.json       same-team pair winrates
  model/artifacts/counters.json      lane matchup winrates
  model/artifacts/teams.json         team rolling winrates
  model/artifacts/roles.json         champion -> primary role
  model/artifacts/lr_model.json      logistic regression (coeffs + scaler)
  model/artifacts/gbm.joblib         gradient boosting model
  model/artifacts/feature_report.txt the best/worst predictor report

IMPORTANT DESIGN RULES
- Only draft-time information is used as features. Nothing from inside the
  game (gold diffs, kills, etc. of that game) — that would be leakage.
- Champion winrates / synergies / team strength are computed from TRAIN
  years only, then evaluated on the most recent year as a held-out test set.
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

DATA_DIR = "data"
OUT_DIR = os.path.join("model", "artifacts")
TEST_YEAR = 2026        
SMOOTH_GAMES = 25        
MIN_PAIR_GAMES = 8       
ROLES = ["top", "jng", "mid", "bot", "sup"]



ALIASES = {
    "nunuwillump": "nunu", "wukong": "monkeyking", "renataglasc": "renata",
    "drmundo": "drmundo", "belveth": "belveth",
}

def norm(name):
    """Normalize champion names so 'K'Sante', 'KSante', 'k sante' all match."""
    if not isinstance(name, str):
        return ""
    key = re.sub(r"[^a-z]", "", name.lower())
    return ALIASES.get(key, key)

def pct(x):
    """'57%' -> 0.57, '57.4' -> 0.574, handles NaN."""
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
                                 "player": row.get(f"player{i}_playername")}
                g[f"{side}_team"] = row.get(f"player{i}_teamname")
                if side == "blue":
                    g["blue_win"] = int(row.get(f"player{i}_result", 0))
            if ok and len(g["blue"]) == 5 and len(g["red"]) == 5:
                games.append(g)
    games.sort(key=lambda g: (g["year"], str(g["patch"]), str(g["gameid"])))
    print(f"  loaded {len(games)} complete games")
    return games



def build_champ_tables(train_games):
    """Champion winrate + presence, synergy pairs, roles — from train data only."""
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
    """Expanding (time-ordered) winrate per team BEFORE each game — no leakage."""
    w, n = defaultdict(float), defaultdict(int)
    per_game = []
    for g in games:
        bt, rt = g["blue_team"], g["red_team"]
        per_game.append((smooth(w[bt], n[bt], k=10), smooth(w[rt], n[rt], k=10)))
        w[bt] += g["blue_win"]; n[bt] += 1
        w[rt] += 1 - g["blue_win"]; n[rt] += 1
    final = {t: smooth(w[t], n[t], k=10) for t in n}
    return per_game, final

def load_counters():
    """Lane matchup winrates: counters['a|b'] = winrate of a vs b in lane."""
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
    """Per-year pro meta stats (prio, GD@15, winrate) from champions CSVs."""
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



FEATURES = [
    "champ_wr_diff",      
    "presence_diff",    
    "synergy_diff",       
    "counter_score",     
    "prio_diff",        
    "gd15_diff",         
    "team_wr_diff",       
    "comfort_diff",       
]

def featurize(g, T, team_wr_pair=None):
    """T = dict of lookup tables. Returns feature vector for one game/draft."""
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
            f"{str(g[side][r]['player']).strip().lower()}|{champs[r]}", 0.5)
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

    return [
        bwr - rwr,
        bpres - rpres,
        bsyn - rsyn,
        counter_score,
        np.nan_to_num(bprio - rprio),
        np.nan_to_num(bgd - rgd) / 100.0,   
        team_diff,
        bcomf - rcomf,
    ]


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


    scaler = StandardScaler().fit(X)
    lr = LogisticRegression(C=1.0, max_iter=2000).fit(scaler.transform(X), y)
    gbm = HistGradientBoostingClassifier(
        max_depth=3, learning_rate=0.05, max_iter=400,
        validation_fraction=0.15, random_state=42).fit(X, y)

    def report(name, model, Xs, Xr):
        p = model.predict_proba(Xs if name == "LogReg" else Xr)[:, 1]
        return (roc_auc_score(yt, p), accuracy_score(yt, p > 0.5), log_loss(yt, p))

    lines = []
    lines.append("=" * 66)
    lines.append("DRAFT WIN-PROBABILITY MODEL - EVALUATION & FEATURE REPORT")
    lines.append(f"Train: years < {TEST_YEAR} ({len(y)} games)   "
                 f"Test: {TEST_YEAR} ({len(yt)} games)")
    lines.append(f"Blue-side base winrate in train: {y.mean():.3f}")
    lines.append("=" * 66)
    if len(yt) > 0:
        for name, m in (("LogReg", lr), ("GradBoost", gbm)):
            auc, acc, ll = report(name, m, scaler.transform(Xt), Xt)
            lines.append(f"{name:>10}:  AUC={auc:.3f}  acc={acc:.3f}  logloss={ll:.3f}")
        lines.append("(Draft-only models typically land at AUC 0.55-0.62; the")
        lines.append(" team-strength feature is what pushes it meaningfully higher.)")
    lines.append("")


    coefs = lr.coef_[0]
    perm = permutation_importance(gbm, Xt, yt, n_repeats=20, random_state=42) \
        if len(yt) > 50 else permutation_importance(gbm, X, y, n_repeats=10,
                                                    random_state=42)
    order = np.argsort(-np.abs(coefs))
    lines.append("FEATURE IMPORTANCE (LogReg standardized coefs | GBM permutation)")
    lines.append("-" * 66)
    for i in order:
        lines.append(f"  {FEATURES[i]:<16} coef={coefs[i]:+.3f}   "
                     f"perm={perm.importances_mean[i]:+.4f}")
    lines.append("")

    best = [FEATURES[i] for i in order[:3]]
    worst = [FEATURES[i] for i in order if abs(coefs[i]) < 0.05
             and perm.importances_mean[i] <= 0.001]
    lines.append(f"BEST predictors:  {', '.join(best)}")
    lines.append(f"WEAK predictors (candidates to drop): "
                 f"{', '.join(worst) if worst else 'none clearly useless'}")
    lines.append("")
    lines.append("DATA YOU COULD ADD TO IMPROVE THE MODEL")
    lines.append("-" * 66)
    lines.append(" 1. Patch-level champion stats (your yearly sheets average over")
    lines.append("    a whole season; metas shift every patch).")
    lines.append(" 2. Player names per draft slot in the UI, so comfort_diff can")
    lines.append("    fire at prediction time (it only helps in backtests now).")
    lines.append(" 3. Recent-form team ratings (Elo/Glicko instead of raw winrate).")
    lines.append(" 4. Champion class/damage-type composition (AD/AP split, engage,")
    lines.append("    frontline count) - derivable from Data Dragon tags.")
    lines.append(" 5. Solo-queue winrates per patch as a prior for rarely-picked")
    lines.append("    pro champions (your counters file already helps here).")
    report_txt = "\n".join(lines)
    print("\n" + report_txt)
    with open(os.path.join(OUT_DIR, "feature_report.txt"), "w") as f:
        f.write(report_txt)

   
    json.dump({"champ_wr": champ_wr, "presence": presence,
               "counts": champ_cnt},
              open(os.path.join(OUT_DIR, "champ_stats.json"), "w"))
    json.dump(synergy, open(os.path.join(OUT_DIR, "synergy.json"), "w"))
    json.dump(counters, open(os.path.join(OUT_DIR, "counters.json"), "w"))
    json.dump(team_wr_final, open(os.path.join(OUT_DIR, "teams.json"), "w"))
    json.dump(roles, open(os.path.join(OUT_DIR, "roles.json"), "w"))
    # latest year's meta stats for serving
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
    print(f"\nArtifacts written to {OUT_DIR}/")

if __name__ == "__main__":
    main()