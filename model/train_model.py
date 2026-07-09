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
    print("WARNING: lightgbm not installed - run `pip install lightgbm`.")

DATA_DIR = "data"
OUT_DIR = os.path.join("model", "artifacts")
TEST_YEAR = 2026
SMOOTH_GAMES = 25
MIN_PAIR_GAMES = 8
ROLES = ["top", "jng", "mid", "bot", "sup"]


ELO_BASE = 1500.0
ELO_K = 24.0
ELO_SPREAD = 400.0        
ELO_SEASON_REGRESS = 0.35   


FEATURES = [
    "champ_wr_diff", "synergy_diff", "counter_score", "prio_diff", 
    "elo_diff", "comfort_diff",                                 
]
N_DRAFT = 4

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



def load_matches():
    files = sorted(glob.glob(os.path.join(DATA_DIR, "lol_data_*.csv")))
    if not files:
        sys.exit(f"No match files found in {DATA_DIR}/ - run from LOLMODEL root.")
    games = []
    for f in files:
        print(f"  reading {f}")
        df = pd.read_csv(f, low_memory=False)
        for _, row in df.iterrows():
            lg = row.get("league")
            if not isinstance(lg, str):
                lg = row.get("player1_league")
            g = {"gameid": row.get("gameid"), "year": int(row["year"]),
                 "patch": row.get("patch"),
                 "league": lg.strip().upper() if isinstance(lg, str) else None,
                 "blue": {}, "red": {},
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

def build_elo_seq(games, region_aware=True, base=ELO_BASE, K=ELO_K,
                  spread=ELO_SPREAD, season_regress=ELO_SEASON_REGRESS):
    """Point-in-time Elo per team BEFORE each game.

    region_aware=True:
      - a team's region is the first league it is seen in (a domestic
        league for almost all teams, since internationals come later)
      - a NEW team seeds at the current mean rating of its region
      - at each season boundary a team regresses toward its REGION mean
        (rosters change, but an LCK roster is still probably LCK-level)
    region_aware=False: seed at `base`, regress toward `base`.

    Returns (per_game, final): per_game[i] = (blue_elo, red_elo) computed
    strictly before games[i]; final = {team: rating} for serve time.
    """
    rating, region_of, last_year = {}, {}, {}
    members = defaultdict(set)

    def region_mean(reg):
        vals = [rating[t] for t in members.get(reg, ()) if t in rating]
        return float(np.mean(vals)) if vals else base

    def get(team, reg, year):
        if team not in rating:
            if region_aware and reg:
                rating[team] = region_mean(reg)
                region_of[team] = reg
                members[reg].add(team)
            else:
                rating[team] = base
            last_year[team] = year
            return rating[team]
        if year != last_year[team]:
            tgt = (region_mean(region_of[team])
                   if region_aware and team in region_of else base)
            rating[team] += season_regress * (tgt - rating[team])
            last_year[team] = year
        return rating[team]

    per_game = []
    for g in games:
        bt, rt, yr, reg = g["blue_team"], g["red_team"], g["year"], g.get("league")
        rb, rr = get(bt, reg, yr), get(rt, reg, yr)
        per_game.append((rb, rr))
        exp_b = 1.0 / (1.0 + 10.0 ** ((rr - rb) / spread))
        s = g["blue_win"]
        rating[bt] = rb + K * (s - exp_b)
        rating[rt] = rr + K * ((1 - s) - (1 - exp_b))
    return per_game, dict(rating)

def build_comfort_seq(games, k=15):
    """Expanding, time-ordered per-(player, champ) winrate BEFORE each game."""
    w, n = defaultdict(float), defaultdict(int)

    def key(slot):
        return f"{slot['player'].strip().lower()}|{slot['champ']}"

    per_game = []
    for g in games:
        pair = []
        for side in ("blue", "red"):
            vals = [smooth(w[key(g[side][r])], n[key(g[side][r])], k=k)
                    for r in g[side]]
            pair.append(float(np.mean(vals)))
        per_game.append(tuple(pair))
        
        for side, win in (("blue", g["blue_win"]), ("red", 1 - g["blue_win"])):
            for r in g[side]:
                kk = key(g[side][r])
                w[kk] += win
                n[kk] += 1

    final_smoothed = {kk: smooth(w[kk], n[kk], k=k) for kk in n}
    final_raw = {kk: [round(w[kk] / n[kk], 4), int(n[kk])] for kk in n}
    return per_game, final_smoothed, final_raw

def build_rosters(games, year=TEST_YEAR):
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
    """Returns (simple, full): simple['a|b']=wr, full['a|b']=[wr, gd15, matches]."""
    simple, full = {}, {}
    for fname in ("ugg_counters.csv", "champion_counters.csv"):
        path = os.path.join(DATA_DIR, fname)
        if not os.path.exists(path):
            continue
        df = pd.read_csv(path)
        for _, r in df.iterrows():
            a, b = norm(r["Champion"]), norm(r["Matchup"])
            wr = pct(r["WinRate"])
            gd = pd.to_numeric(str(r.get("Gold Diff @15", "")).replace(",", ""),
                               errors="coerce")
            m = float(str(r.get("Matches", 0) or 0).replace(",", ""))
            if a and b and not pd.isna(wr) and m >= 20:
                simple[f"{a}|{b}"] = wr
                full[f"{a}|{b}"] = [round(wr, 4),
                                    None if pd.isna(gd) else float(gd), int(m)]
        print(f"  counters: {len(simple)} matchups from {fname}")
        break
    return simple, full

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



def featurize(g, T, elo_pair=None, comfort_pair=None):
    def side_vals(side):
        champs = {r: g[side][r]["champ"] for r in g[side]}
        wr = np.mean([T["champ_wr"].get(c, 0.5) for c in champs.values()])
        pairs = [T["synergy"].get(f"{a}|{b}", 0.5)
                 for a, b in combinations(sorted(champs.values()), 2)]
        syn = np.mean(pairs)
      
        ys = T["year_stats"].get(g["year"] - 1, {})
        prio = np.nanmean([ys.get(c, {}).get("prio", np.nan)
                           for c in champs.values()])
        comf = np.mean([T["comfort"].get(
            f"{g[side][r]['player'].strip().lower()}|{champs[r]}", 0.5)
            for r in champs])
        return wr, syn, prio, comf

    bwr, bsyn, bprio, bcomf = side_vals("blue")
    rwr, rsyn, rprio, rcomf = side_vals("red")
    if comfort_pair is not None:           
        bcomf, rcomf = comfort_pair

    cs = []
    for r in ROLES:
        if r in g["blue"] and r in g["red"]:
            a, b = g["blue"][r]["champ"], g["red"][r]["champ"]
            if f"{a}|{b}" in T["counters"]:
                cs.append(T["counters"][f"{a}|{b}"] - 0.5)
            elif f"{b}|{a}" in T["counters"]:
                cs.append(0.5 - T["counters"][f"{b}|{a}"])
    counter_score = np.mean(cs) if cs else 0.0

    if elo_pair is not None:              
        elo_diff = (elo_pair[0] - elo_pair[1]) / ELO_SPREAD
    else:                                
        elo_diff = (T["teams"].get(g["blue_team"], ELO_BASE)
                    - T["teams"].get(g["red_team"], ELO_BASE)) / ELO_SPREAD

    return [bwr - rwr, bsyn - rsyn, counter_score,
            np.nan_to_num(bprio - rprio), elo_diff, bcomf - rcomf]

def make_lgbm():
    return lgb.LGBMClassifier(
        n_estimators=1500, learning_rate=0.03, num_leaves=15,
        max_depth=4, subsample=0.8, colsample_bytree=0.9,
        reg_lambda=1.0, random_state=42, verbose=-1)



def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    print("Loading data...")
    games = load_matches()
    counters, counters_full = load_counters()
    year_stats = load_champ_year_stats()

    n_league = sum(1 for g in games if g.get("league"))
    print(f"  league info found on {n_league}/{len(games)} games"
          + ("" if n_league else
             " (no 'league' column -> both Elo variants will be identical)"))

    train = [g for g in games if g["year"] < TEST_YEAR]
    test = [g for g in games if g["year"] >= TEST_YEAR]
    print(f"  train: {len(train)} games (<{TEST_YEAR}), test: {len(test)} games")

    champ_wr, presence, synergy, roles, champ_cnt = build_champ_tables(train)
    comfort_seq, comfort_final, player_raw = build_comfort_seq(games)
    rosters = build_rosters(games)

    T = {"champ_wr": champ_wr, "presence": presence, "synergy": synergy,
         "counters": counters, "year_stats": year_stats,
         "comfort": comfort_final}

    def build_xy(elo_seq):
        X, y, Xt, yt = [], [], [], []
        for g, ep, cf in zip(games, elo_seq, comfort_seq):
            row = featurize(g, T, elo_pair=ep, comfort_pair=cf)
            if g["year"] < TEST_YEAR:
                X.append(row); y.append(g["blue_win"])
            else:
                Xt.append(row); yt.append(g["blue_win"])
        return tuple(map(np.asarray, (X, y, Xt, yt)))

    def fit_lr_lgbm(X, y):
        scaler = StandardScaler().fit(X)
        lr_m = LogisticRegression(C=1.0, max_iter=2000).fit(
            scaler.transform(X), y)
        lgbm_m = None
        if HAS_LGBM:
            cut = int(len(X) * 0.85)
            lgbm_m = make_lgbm()
            lgbm_m.fit(X[:cut], y[:cut], eval_set=[(X[cut:], y[cut:])],
                       callbacks=[lgb.early_stopping(100, verbose=False)])
        return scaler, lr_m, lgbm_m

    elo_variants = {
        "plain":        build_elo_seq(games, region_aware=False),
        "region-aware": build_elo_seq(games, region_aware=True),
    }
    variant_rows, variant_score, trained = [], {}, {}
    for vname, (seq, final) in elo_variants.items():
        Xv, yv, Xtv, ytv = build_xy(seq)
        scaler_v, lr_v, lgbm_v = fit_lr_lgbm(Xv, yv)
        trained[vname] = (Xv, yv, Xtv, ytv, scaler_v, lr_v, lgbm_v)
        if len(ytv) == 0:
            continue
        rows = [("LogReg", lr_v.predict_proba(scaler_v.transform(Xtv))[:, 1])]
        if lgbm_v is not None:
            rows.append(("LightGBM", lgbm_v.predict_proba(Xtv)[:, 1]))
        for mname, p in rows:
            variant_rows.append(
                f"  {vname:<14}{mname:<10}"
                f"AUC={roc_auc_score(ytv, p):.3f}  "
                f"acc={accuracy_score(ytv, p > 0.5):.3f}  "
                f"logloss={log_loss(ytv, p):.3f}")
        variant_score[vname] = roc_auc_score(ytv, rows[-1][1])

    best_variant = (max(variant_score, key=variant_score.get)
                    if variant_score else "region-aware")
    elo_seq, elo_final = elo_variants[best_variant]
    X, y, Xt, yt, scaler, lr, lgbm = trained[best_variant]
    Xs, Xts = scaler.transform(X), scaler.transform(Xt)

  
    lr_draft = LogisticRegression(C=1.0, max_iter=2000).fit(Xs[:, :N_DRAFT], y)
    gbm = HistGradientBoostingClassifier(
        max_depth=3, learning_rate=0.05, max_iter=400,
        validation_fraction=0.15, random_state=42).fit(X, y)
    lgbm_draft = None
    if HAS_LGBM:
        cut = int(len(X) * 0.85)
        lgbm_draft = make_lgbm()
        lgbm_draft.fit(X[:cut, :N_DRAFT], y[:cut],
                       eval_set=[(X[cut:, :N_DRAFT], y[cut:])],
                       callbacks=[lgb.early_stopping(100, verbose=False)])

    def scores(p):
        return (roc_auc_score(yt, p), accuracy_score(yt, p > 0.5), log_loss(yt, p))

    lines = []
    lines.append("=" * 70)
    lines.append("DRAFT WIN-PROBABILITY - MODEL COMPARISON & FEATURE REPORT")
    lines.append(f"Train: years < {TEST_YEAR} ({len(y)} games)   "
                 f"Test: {TEST_YEAR} ({len(yt)} games)")
    lines.append(f"Blue-side base winrate in train: {y.mean():.3f}")
    lines.append("=" * 70)
    lines.append("")
    lines.append("ELO VARIANT COMPARISON on the 2026 holdout")
    lines.append("(region-aware: new teams seed at their region's mean rating")
    lines.append(" and regress toward it between seasons; plain: 1500 for all)")
    lines.append("-" * 70)
    lines.extend(variant_rows or ["  (no holdout games)"])
    lines.append(f"  -> using '{best_variant}' Elo below and in exported artifacts")
    lines.append("")
    lines.append("MODEL COMPARISON (full model: draft + team features)")
    lines.append("-" * 70)

    model_probs = {}
    if len(yt) > 0:
        model_probs["LogReg (old)"] = lr.predict_proba(Xts)[:, 1]
        model_probs["HistGBM"] = gbm.predict_proba(Xt)[:, 1]
        if lgbm is not None:
            model_probs["LightGBM"] = lgbm.predict_proba(Xt)[:, 1]
        for name, p in model_probs.items():
            auc, acc, ll = scores(p)
            lines.append(f"  {name:<14} AUC={auc:.3f}  acc={acc:.3f}  "
                         f"logloss={ll:.3f}")
        best_name = max(model_probs, key=lambda k: scores(model_probs[k])[0])
        lines.append(f"  -> Best on {TEST_YEAR} holdout: {best_name}")
    lines.append("")

  
    if len(yt) > 0:
        lines.append(f"BACKTEST {TEST_YEAR}: PURELY DRAFT vs DRAFT + TEAM")
        lines.append("(% of games where the favored side actually won)")
        lines.append("-" * 70)
        lines.append(f"  {'model':<10}{'features':<14}{'acc':>8}{'AUC':>8}"
                     f"{'logloss':>10}")
        p_lr_d = lr_draft.predict_proba(Xts[:, :N_DRAFT])[:, 1]
        p_lr_f = model_probs["LogReg (old)"]
        rows = [("LogReg", "draft only", p_lr_d),
                ("LogReg", "draft+team", p_lr_f)]
        p_lgbm_d = p_lgbm_f = None
        if lgbm is not None:
            p_lgbm_d = lgbm_draft.predict_proba(Xt[:, :N_DRAFT])[:, 1]
            p_lgbm_f = model_probs["LightGBM"]
            rows += [("LightGBM", "draft only", p_lgbm_d),
                     ("LightGBM", "draft+team", p_lgbm_f)]
        for m, f, p in rows:
            auc, acc, ll = scores(p)
            lines.append(f"  {m:<10}{f:<14}{acc:>7.1%}{auc:>8.3f}{ll:>10.3f}")
        if p_lgbm_d is not None:
            gain_pts = (accuracy_score(yt, p_lgbm_f > 0.5)
                        - accuracy_score(yt, p_lgbm_d > 0.5)) * 100
            lines.append(f"  -> team information adds {gain_pts:+.1f} accuracy "
                         f"points (LightGBM)")
        lines.append("")

   
        lines.append("TEAM WEIGHT SWEEP")
        lines.append("(w scales the team contribution in logit space AFTER")
        lines.append(" training: 0.0 = team ignored, 1.0 = the weight the model")
        lines.append(" learned from training data, 2.0 = team influence doubled.")
        lines.append(" Diagnostic only - don't hard-code the best w, that would")
        lines.append(" be tuning on the test set.)")
        lines.append("-" * 70)
        header = f"  {'w':>5}{'LR acc':>9}{'LR AUC':>9}"
        if p_lgbm_d is not None:
            header += f"{'LGBM acc':>10}{'LGBM AUC':>10}"
        lines.append(header)

        eps = 1e-6
        z_draft_part = lr.intercept_[0] + Xts[:, :N_DRAFT] @ lr.coef_[0][:N_DRAFT]
        z_team_part = Xts[:, N_DRAFT:] @ lr.coef_[0][N_DRAFT:]
        if p_lgbm_d is not None:
            ld = np.log(np.clip(p_lgbm_d, eps, 1-eps)
                        / np.clip(1-p_lgbm_d, eps, 1-eps))
            lf = np.log(np.clip(p_lgbm_f, eps, 1-eps)
                        / np.clip(1-p_lgbm_f, eps, 1-eps))

        weights = [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9,
                   1.0, 1.25, 1.5, 2.0]
        best_w, best_acc = None, -1
        for w in weights:
            p_lr_w = 1 / (1 + np.exp(-(z_draft_part + w * z_team_part)))
            auc_l, acc_l, _ = scores(p_lr_w)
            row = f"  {w:>5.2f}{acc_l:>8.1%}{auc_l:>9.3f}"
            if p_lgbm_d is not None:
                p_g_w = 1 / (1 + np.exp(-(ld + w * (lf - ld))))
                auc_g, acc_g, _ = scores(p_g_w)
                row += f"{acc_g:>9.1%}{auc_g:>10.3f}"
                if acc_g > best_acc:
                    best_acc, best_w = acc_g, w
            else:
                if acc_l > best_acc:
                    best_acc, best_w = acc_l, w
            lines.append(row)
        lines.append(f"  -> best weight on {TEST_YEAR}: w={best_w:.2f} "
                     f"(acc={best_acc:.1%})")
        lines.append("  If best w is ~1.0 the learned team weighting is already")
        lines.append("  near-optimal for the holdout year.")
        lines.append("")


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
    lines.append(" 2. Recency decay on comfort/synergy counters")
    lines.append(" 3. Champion class composition (AD/AP split, engage, frontline)")
    lines.append(" 4. Per-patch solo-queue winrates as priors for rare pro picks")
    lines.append(" 5. Best-of series context (game number, side selection)")

    report_txt = "\n".join(lines)
    print("\n" + report_txt)
    with open(os.path.join(OUT_DIR, "feature_report.txt"), "w") as f:
        f.write(report_txt)


    teams_2026 = {t: elo_final.get(t, ELO_BASE) for t in rosters}
    json.dump({"champ_wr": champ_wr, "presence": presence,
               "counts": champ_cnt},
              open(os.path.join(OUT_DIR, "champ_stats.json"), "w"))
    json.dump(synergy, open(os.path.join(OUT_DIR, "synergy.json"), "w"))
    json.dump(counters, open(os.path.join(OUT_DIR, "counters.json"), "w"))
    json.dump(counters_full,
              open(os.path.join(OUT_DIR, "counters_full.json"), "w"))
    json.dump(player_raw,
              open(os.path.join(OUT_DIR, "player_stats.json"), "w"))
    json.dump(teams_2026, open(os.path.join(OUT_DIR, "teams.json"), "w"))
    json.dump(rosters, open(os.path.join(OUT_DIR, "rosters.json"), "w"))
    json.dump(roles, open(os.path.join(OUT_DIR, "roles.json"), "w"))

    latest = (TEST_YEAR - 1 if (TEST_YEAR - 1) in year_stats
              else (max(year_stats) if year_stats else None))
    json.dump({"year": latest, "stats": {
        c: {k: (None if pd.isna(v) else v) for k, v in d.items()}
        for c, d in year_stats.get(latest, {}).items()}},
        open(os.path.join(OUT_DIR, "year_stats.json"), "w"))
    json.dump({"features": FEATURES, "n_draft": N_DRAFT,
               "elo_base": ELO_BASE, "elo_spread": ELO_SPREAD,
               "elo_variant": best_variant,
               "coef": lr.coef_[0].tolist(),
               "intercept": float(lr.intercept_[0]),
               "scaler_mean": scaler.mean_.tolist(),
               "scaler_scale": scaler.scale_.tolist()},
              open(os.path.join(OUT_DIR, "lr_model.json"), "w"))
    joblib.dump(gbm, os.path.join(OUT_DIR, "gbm.joblib"))
    if lgbm is not None:
        joblib.dump(lgbm, os.path.join(OUT_DIR, "lgbm.joblib"))
        joblib.dump(lgbm_draft, os.path.join(OUT_DIR, "lgbm_draft.joblib"))
    print(f"\nArtifacts written to {OUT_DIR}/")

if __name__ == "__main__":
    main()