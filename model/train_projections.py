"""Train point-in-time regressors for projected kills per side and game
length, exporting artifacts consumed by serve.py:

    artifacts/pace.json            decayed pace tables + feature spec
    artifacts/lgbm_kills.joblib    side-kills regressor
    artifacts/lgbm_length.joblib   game-length regressor (minutes)

Same methodology as train_model.py: one chronological pass, every feature
computed only from games strictly before the current one, exponential
time decay. Run from repo root:  python model/train_projections.py
"""
import glob
import json
import os
import sys
from collections import defaultdict

import joblib
import numpy as np
import pandas as pd

from train_model import DATA_DIR, OUT_DIR, TEST_YEAR, load_game_meta, norm

try:
    import lightgbm as lgb
    HAS_LGBM = True
except ImportError:
    HAS_LGBM = False

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

HL_CHAMP = 90       # champion pace half-life (days)
HL_TEAM = 60        # team pace
HL_LEAGUE = 180     # league pace
K_SMOOTH = 10       # pseudo-games pulling a sparse mean toward its prior

KILL_FEATURES = ["own_champ_k", "opp_champ_k", "own_team_kf", "own_team_ka",
                 "opp_team_kf", "opp_team_ka", "league_k", "is_blue"]
LEN_FEATURES = ["champ_len_b", "champ_len_r", "team_len_b", "team_len_r",
                "league_len"]


class DecayedMean:
    """Exponentially-decayed running mean of a value."""

    def __init__(self, half_life_days):
        self.hl = half_life_days
        self.s = defaultdict(float)
        self.n = defaultdict(float)
        self.t = {}

    def _decay(self, key, now):
        last = self.t.get(key)
        if last is None:
            return 0.0, 0.0
        f = 0.5 ** ((now - last).days / self.hl)
        return self.s[key] * f, self.n[key] * f

    def peek(self, key, now, prior, k=K_SMOOTH):
        s, n = self._decay(key, now)
        return (s + prior * k) / (n + k)

    def update(self, key, value, now):
        s, n = self._decay(key, now)
        self.s[key], self.n[key] = s + value, n + 1.0
        self.t[key] = now

    def snapshot(self, now, prior, k=K_SMOOTH):
        return {key: round((self._decay(key, now)[0] + prior * k)
                           / (self._decay(key, now)[1] + k), 3)
                for key in self.t}


def load_pace_games():
    meta = load_game_meta()
    games = []
    for f in sorted(glob.glob(os.path.join(DATA_DIR, "lol_data_*.csv"))):
        print(f"  reading {f}")
        df = pd.read_csv(f, low_memory=False)
        n = len(df)
        lg = (df["league"].astype(str).str.strip().str.upper().values
              if "league" in df else [""] * n)
        length = pd.to_numeric(df["gamelength"], errors="coerce").values
        cols = {}
        for i in range(1, 11):
            cols[i] = {
                "side": df[f"player{i}_side"].astype(str).str.lower().values,
                "champ": [norm(c) for c in df[f"player{i}_champion"].values],
                "team": df[f"player{i}_teamname"].values,
                "tk": pd.to_numeric(df[f"player{i}_teamkills"],
                                    errors="coerce").values,
            }
        gid = df["gameid"].astype(str).values
        yr = df["year"].astype(int).values
        for r in range(n):
            g = {"gameid": gid[r], "year": int(yr[r]), "league": lg[r],
                 "len_min": length[r] / 60.0 if np.isfinite(length[r]) else None,
                 "champs": {"blue": [], "red": []},
                 "team": {"blue": None, "red": None},
                 "kills": {"blue": None, "red": None}}
            ok = g["len_min"] is not None and 10 <= g["len_min"] <= 120
            for i in range(1, 11):
                sd, ch = cols[i]["side"][r], cols[i]["champ"][r]
                if sd not in ("blue", "red") or not ch:
                    ok = False
                    break
                g["champs"][sd].append(ch)
                g["team"][sd] = cols[i]["team"][r]
                if np.isfinite(cols[i]["tk"][r]):
                    g["kills"][sd] = float(cols[i]["tk"][r])
            if not (ok and len(g["champs"]["blue"]) == 5
                    and len(g["champs"]["red"]) == 5
                    and g["kills"]["blue"] is not None
                    and g["kills"]["red"] is not None):
                continue
            dt = meta.get(g["gameid"])
            try:
                g["date"] = pd.Timestamp(dt) if isinstance(dt, str) else None
            except ValueError:
                g["date"] = None
            games.append(g)
    games.sort(key=lambda g: (
        g["date"] if g["date"] is not None
        else pd.Timestamp(f"{g['year']}-01-01"), g["gameid"]))
    prev = None
    for g in games:
        if g["date"] is None:
            g["date"] = prev if prev is not None \
                else pd.Timestamp(f"{g['year']}-01-01")
        prev = g["date"]
    print(f"  loaded {len(games)} games with kills + length")
    return games


def build(games):
    champ_k = DecayedMean(HL_CHAMP)    # own-side kills when champ is picked
    champ_len = DecayedMean(HL_CHAMP)
    team_kf = DecayedMean(HL_TEAM)     # kills for
    team_ka = DecayedMean(HL_TEAM)     # kills against
    team_len = DecayedMean(HL_TEAM)
    lg_k = DecayedMean(HL_LEAGUE)      # total kills per game in league
    lg_len = DecayedMean(HL_LEAGUE)
    g_k, g_len, g_n = 24.0, 32.0, 0.0  # global running means as priors

    Xk, yk, Xl, yl, years = [], [], [], [], []
    for g in games:
        now, lgu = g["date"], g["league"]
        lk = lg_k.peek(lgu, now, g_k)
        ll = lg_len.peek(lgu, now, g_len)
        side_feat = {}
        for side, opp in (("blue", "red"), ("red", "blue")):
            t, ot = g["team"][side], g["team"][opp]
            side_feat[side] = dict(
                champ_k=float(np.mean([champ_k.peek(c, now, lk / 2)
                                       for c in g["champs"][side]])),
                champ_len=float(np.mean([champ_len.peek(c, now, ll)
                                         for c in g["champs"][side]])),
                kf=team_kf.peek(t, now, lk / 2),
                ka=team_ka.peek(t, now, lk / 2),
                tlen=team_len.peek(t, now, ll),
            )
        b, r = side_feat["blue"], side_feat["red"]
        Xk.append([b["champ_k"], r["champ_k"], b["kf"], b["ka"],
                   r["kf"], r["ka"], lk, 1.0])
        yk.append(g["kills"]["blue"])
        Xk.append([r["champ_k"], b["champ_k"], r["kf"], r["ka"],
                   b["kf"], b["ka"], lk, 0.0])
        yk.append(g["kills"]["red"])
        Xl.append([b["champ_len"], r["champ_len"], b["tlen"], r["tlen"], ll])
        yl.append(g["len_min"])
        years.extend([g["year"], g["year"]])

        total = g["kills"]["blue"] + g["kills"]["red"]
        for side, opp in (("blue", "red"), ("red", "blue")):
            t = g["team"][side]
            for c in g["champs"][side]:
                champ_k.update(c, g["kills"][side], now)
                champ_len.update(c, g["len_min"], now)
            team_kf.update(t, g["kills"][side], now)
            team_ka.update(t, g["kills"][opp], now)
            team_len.update(t, g["len_min"], now)
        lg_k.update(lgu, total, now)
        lg_len.update(lgu, g["len_min"], now)
        g_k = (g_k * g_n + total) / (g_n + 1)
        g_len = (g_len * g_n + g["len_min"]) / (g_n + 1)
        g_n += 1

    now = games[-1]["date"]
    snap = {
        "kill_features": KILL_FEATURES, "len_features": LEN_FEATURES,
        "champ_k": champ_k.snapshot(now, g_k / 2),
        "champ_len": champ_len.snapshot(now, g_len),
        "team_kf": team_kf.snapshot(now, g_k / 2),
        "team_ka": team_ka.snapshot(now, g_k / 2),
        "team_len": team_len.snapshot(now, g_len),
        "league_k": lg_k.snapshot(now, g_k),
        "league_len": lg_len.snapshot(now, g_len),
        "global_k": round(g_k, 3), "global_len": round(g_len, 3),
        "snapshot_date": str(now),
    }
    return (np.array(Xk), np.array(yk), np.array(Xl), np.array(yl),
            np.array(years), snap)


def make_reg():
    if HAS_LGBM:
        return lgb.LGBMRegressor(n_estimators=700, learning_rate=0.04,
                                 num_leaves=31, max_depth=5, subsample=0.8,
                                 colsample_bytree=0.9, reg_lambda=1.0,
                                 random_state=42, verbose=-1)
    from sklearn.linear_model import Ridge
    return Ridge(alpha=1.0)


def main():
    print("Loading data...")
    games = load_pace_games()
    Xk, yk, Xl, yl, years_k, snap = build(games)
    years_l = years_k[::2]

    trk, tek = years_k < TEST_YEAR, years_k >= TEST_YEAR
    trl, tel = years_l < TEST_YEAR, years_l >= TEST_YEAR

    mk, ml = make_reg(), make_reg()
    mk.fit(Xk[trk], yk[trk])
    ml.fit(Xl[trl], yl[trl])

    if tek.sum():
        pk, pl = mk.predict(Xk[tek]), ml.predict(Xl[tel])
        base_k = Xk[tek][:, KILL_FEATURES.index("league_k")] / 2
        base_l = Xl[tel][:, LEN_FEATURES.index("league_len")]
        print(f"\nEVAL ON {TEST_YEAR} ({tel.sum()} games)")
        print(f"  side kills  MAE {np.abs(pk - yk[tek]).mean():.2f} "
              f"(league-mean baseline {np.abs(base_k - yk[tek]).mean():.2f})")
        print(f"  length(min) MAE {np.abs(pl - yl[tel]).mean():.2f} "
              f"(league-mean baseline {np.abs(base_l - yl[tel]).mean():.2f})")
        print(f"  actual 2026 means: {yk[tek].mean():.1f} kills/side, "
              f"{yl[tel].mean():.1f} min")

    mk_all, ml_all = make_reg(), make_reg()
    mk_all.fit(Xk, yk)
    ml_all.fit(Xl, yl)

    json.dump(snap, open(os.path.join(OUT_DIR, "pace.json"), "w"))
    joblib.dump(mk_all, os.path.join(OUT_DIR, "lgbm_kills.joblib"))
    joblib.dump(ml_all, os.path.join(OUT_DIR, "lgbm_length.joblib"))
    print(f"\nWrote pace.json, lgbm_kills.joblib, lgbm_length.joblib "
          f"to {OUT_DIR}/ (refit on all games)")


if __name__ == "__main__":
    main()
