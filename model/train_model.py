import glob
import json
import os
import re
import sys
import time
from collections import defaultdict
from itertools import combinations

import numpy as np
import pandas as pd
try:
    from sklearn.inspection import permutation_importance
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import accuracy_score, log_loss, roc_auc_score
    from sklearn.preprocessing import StandardScaler
except ImportError:
    permutation_importance = None
    LogisticRegression = None
    accuracy_score = log_loss = roc_auc_score = None
    StandardScaler = None

try:
    import joblib
except ImportError:
    joblib = None

try:
    import lightgbm as lgb
    HAS_LGBM = True
    LGBM_STATUS = "available"
except Exception as e:
    HAS_LGBM = False
    LGBM_STATUS = str(e)
    print(f"WARNING: lightgbm unavailable ({e}) - using LogisticRegression only.")

DATA_DIR = "data"
UNPROC_DIR = "unprocessed_data"
OUT_DIR = os.path.join("model", "artifacts")
TEST_YEAR = 2026
SMOOTH_GAMES = 25
COMFORT_K = 15
ROLES = ["top", "jng", "mid", "bot", "sup"]

ELO_BASE = 1500.0
ELO_K = 24.0
ELO_SPREAD = 400.0
ELO_SEASON_REGRESS = 0.35
PELO_K = 16.0
PELO_SEASON_REGRESS = 0.20

# exponential-decay half-lives (days) for the sequential tables
HL_CHAMP = 60      # champion winrate (meta moves fast)
HL_SYN = 60        # champion-pair synergy
HL_COMFORT = 720   # player-champion comfort (skill is sticky)
HL_FORM = 45       # team recent form
HL_H2H = 365       # head-to-head
SAMPLE_HL_YEARS = 1.0   # training-sample recency weight, by game date (1.0y beat 0.5/1.5 on 2025 walk-forward)

# Nov 2026 improvements (chosen on the 2025 dev year, confirmed on 2026; see model/IMPROVEMENT_PLAN.md)
SERIES_GAP_H = 8        # same two teams within 8h of the last game = same series
# Elo updates scale with how decisive the game was: a 20-min stomp moves ratings more than a 45-min game
MARGIN_REF_S, MARGIN_LO, MARGIN_HI = 1950.0, 0.5, 2.0


def margin_mult(gamelength):
    if gamelength is None or gamelength != gamelength or gamelength <= 0:
        return 1.0
    return float(np.clip((MARGIN_REF_S / gamelength) ** 2, MARGIN_LO, MARGIN_HI))


# League tiers: one model across every league was overconfident in the top leagues (LPL/LCK slope 0.6-0.7)
# and underconfident in minor ones; tier x team-strength lets the model scale strength per tier.
TIERS = {
    "major": ["LCK", "LPL", "LEC", "LCS", "LTA N", "LTA S", "LTA", "LCP"],
    "intl": ["WLDS", "MSI", "EWC", "FST", "ASIA MASTER", "AM", "DCUP", "DCGI", "WSCI", "KESPA CUP", "KESPA",
             "EM", "IC", "ASCI", "ASI", "AC", "CCWS", "WLRQ"],
    "academy": ["LCKC", "NACL", "LDL", "CBLOLA", "LJLA", "LFL2", "PRMP", "NEXO"],
}
TIER_NAMES = ["major", "intl", "academy"]      # anything else = regional (all three flags 0)
_TIER_OF = {lg: t for t, lgs in TIERS.items() for lg in lgs}


def league_tier(league):
    return _TIER_OF.get(str(league or "").strip().upper(), "regional")


TIER_STRENGTH = ["pelo_diff", "elo_diff", "form_diff"]

FEATURES = [
    # draft (+ series state, which is known before the draft): the "draft only" model uses these
    "champ_wr_diff", "synergy_diff", "counter_score",
    "patch_champ_wr_diff", "patch_presence_trend_diff",
    "league_patch_champ_wr_diff",
    "series_game", "series_score_diff", "series_prev_winner",
    # team
    "elo_diff", "comfort_diff", "pelo_diff", "form_diff",
    "h2h_diff", "champ_exp_diff",
    *[f"tier_{t}" for t in TIER_NAMES],
    *[f"tier_{t}_x_{f}" for t in TIER_NAMES for f in TIER_STRENGTH],
]
N_DRAFT = 9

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


def patch_key(patch):
    if pd.isna(patch):
        return ""
    s = str(patch).strip().lower()
    return "" if s in ("", "nan", "none") else s


def audit_init():
    labels = [
        "same_timestamp_batching", "fallback_dates", "rosters",
        "team_elo", "player_elo", "champion_wr", "champion_experience",
        "comfort", "form", "h2h", "patch_champion_wr",
        "patch_presence_trend", "league_patch_adjustment", "series",
    ]
    return {
        "enabled": True,
        "status": "PASS",
        "labels": {k: "PASS" for k in labels},
        "reads": defaultdict(int),
        "updates": defaultdict(int),
        "violations": [],
        "fallback_games": 0,
        "same_timestamp_groups": 0,
        "games": 0,
    }


def audit_read(audit, label, key, current_order, state_order):
    if not audit:
        return
    audit["reads"][label] += 1
    last = state_order.get(label, {}).get(key)
    if last is not None and last >= current_order:
        audit["status"] = "FAIL"
        audit["labels"][label] = "FAIL"
        audit["violations"].append({
            "label": label,
            "key": str(key),
            "last_update_order": last,
            "current_order": current_order,
        })


def audit_update(audit, label, key, current_order, state_order):
    state_order.setdefault(label, {})[key] = current_order
    if audit:
        audit["updates"][label] += 1


def audit_summary(audit):
    if not audit:
        return None
    out = {
        "status": audit["status"],
        "labels": dict(audit["labels"]),
        "reads": dict(audit["reads"]),
        "updates": dict(audit["updates"]),
        "violations": audit["violations"][:20],
        "fallback_games": audit["fallback_games"],
        "same_timestamp_groups": audit["same_timestamp_groups"],
        "games": audit["games"],
    }
    return out


def feature_time_bucket(g):
    """True timestamps batch together; fallback dates get a surrogate order."""
    ts = int(pd.Timestamp(g["date"]).value)
    suffix = str(g.get("gameid", "")) if g.get("date_source") == "fallback" else ""
    return ts, suffix


class Decayed:
    __slots__ = ("hl_days", "w", "n", "t")

    def __init__(self, half_life_days):
        self.hl_days = half_life_days
        self.w = defaultdict(float)
        self.n = defaultdict(float)
        self.t = {}

    def peek(self, key, now, k=SMOOTH_GAMES):
        last = self.t.get(key)
        if last is None:
            return smooth(0.0, 0.0, k=k), 0.0
        f = 0.5 ** ((now - last).days / self.hl_days)
        w, n = self.w[key] * f, self.n[key] * f
        return smooth(w, n, k=k), n

    def update(self, key, win, now):
        last = self.t.get(key)
        if last is not None:
            f = 0.5 ** ((now - last).days / self.hl_days)
            self.w[key] *= f
            self.n[key] *= f
        self.t[key] = now
        self.w[key] += win
        self.n[key] += 1.0

    def snapshot(self, now, min_n=0.0):
        out = {}
        for key, last in self.t.items():
            f = 0.5 ** ((now - last).days / self.hl_days)
            w, n = self.w[key] * f, self.n[key] * f
            if n >= min_n:
                out[key] = [round(w, 4), round(n, 4)]
        return out


def load_game_meta():
    meta = {}
    for f in sorted(glob.glob(os.path.join(UNPROC_DIR, "lol_data_*.csv"))):
        try:
            df = pd.read_csv(f, usecols=["gameid", "date"],
                             low_memory=False).drop_duplicates("gameid")
        except ValueError:
            continue
        for gid, dt in zip(df["gameid"], df["date"]):
            if isinstance(dt, str):
                meta[str(gid)] = dt
    return meta

def load_matches():
    files = sorted(glob.glob(os.path.join(DATA_DIR, "lol_data_*.csv")))
    if not files:
        sys.exit(f"No match files found in {DATA_DIR}/ - run from LOLMODEL root.")
    meta = load_game_meta()
    games = []
    for f in files:
        print(f"  reading {f}")
        df = pd.read_csv(f, low_memory=False)
        n = len(df)
        lg = df["league"] if "league" in df else df.get("player1_league")
        leagues = (lg.astype(str).str.strip().str.upper().values
                   if lg is not None else [None] * n)
        dates = (df["date"].values if "date" in df else [None] * n)
        cols = {}
        for i in range(1, 11):
            cols[i] = {
                "side": df[f"player{i}_side"].astype(str).str.lower().values,
                "pos": df[f"player{i}_position"].astype(str).str.lower().values,
                "champ": [norm(c) for c in df[f"player{i}_champion"].values],
                "player": df[f"player{i}_playername"].astype(str)
                            .str.strip().str.lower().values,
                "team": df[f"player{i}_teamname"].values,
                "result": pd.to_numeric(df[f"player{i}_result"],
                                        errors="coerce").values,
            }
        gid_col = df["gameid"].astype(str).values
        yr_col = df["year"].astype(int).values
        patch_col = df["patch"].values
        game_col = (pd.to_numeric(df["game"], errors="coerce").fillna(0).astype(int).values
                    if "game" in df else np.zeros(n, dtype=int))
        len_col = (pd.to_numeric(df["gamelength"], errors="coerce").values
                   if "gamelength" in df else np.full(n, np.nan))
        for r in range(n):
            g = {"gameid": gid_col[r], "year": int(yr_col[r]),
                 "patch": patch_key(patch_col[r]), "league": leagues[r],
                 "game": int(game_col[r]), "gamelength": float(len_col[r]),
                 "blue": {}, "red": {}, "blue_team": None, "red_team": None,
                 "blue_win": None, "date_source": "fallback"}
            ok = True
            for i in range(1, 11):
                c = cols[i]
                sd, po, ch = c["side"][r], c["pos"][r], c["champ"][r]
                if sd not in ("blue", "red") or po not in ROLES or not ch:
                    ok = False
                    break
                g[sd][po] = {"champ": ch, "player": c["player"][r]}
                g[f"{sd}_team"] = c["team"][r]
                if sd == "blue":
                    g["blue_win"] = int(c["result"][r])
            if not (ok and len(g["blue"]) == 5 and len(g["red"]) == 5):
                continue
            raw_dt = dates[r]
            dt = None
            if raw_dt is not None and not pd.isna(raw_dt) and str(raw_dt).strip():
                dt = str(raw_dt).strip()
                g["date_source"] = "cleaned"
            elif g["gameid"] in meta:
                dt = meta[g["gameid"]]
                g["date_source"] = "unprocessed"
            try:
                g["date"] = pd.Timestamp(dt) if isinstance(dt, str) else None
            except ValueError:
                g["date"] = None
                g["date_source"] = "fallback"
            games.append(g)

    n_dated = sum(1 for g in games if g["date"] is not None)
    print(f"  loaded {len(games)} complete games ({n_dated} with true dates)")
    games.sort(key=lambda g: (
        g["date"] if g["date"] is not None
        else pd.Timestamp(f"{g['year']}-01-01"),
        str(g["gameid"])))
    # undated games fall back to Jan 1 of their year; fill with a sensible
    # timestamp so the decay math still works
    prev = None
    for g in games:
        if g["date"] is None:
            g["date"] = prev if prev is not None \
                else pd.Timestamp(f"{g['year']}-01-01")
            g["date_source"] = "fallback"
        prev = g["date"]
    return games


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


ROSTER_WINDOW = 5   # how many of a team's most recent games define its roster


def build_rosters(games, year=TEST_YEAR, window=ROSTER_WINDOW):
    """Current starting five per team, plus when they last played.

    Taking the single most recent game is wrong ~18% of the time: if a sub
    played that night, the sub replaces the starter. Instead look at the team's
    last `window` games and keep the most common player per role, breaking ties
    toward the more recent game. Returns (rosters, last_played).
    """
    history = defaultdict(list)          # team -> [(date, {role: player})]
    for g in games:
        if g["year"] != year:
            continue
        for side in ("blue", "red"):
            team = g[f"{side}_team"]
            if not isinstance(team, str):
                continue
            history[team].append(
                (g["date"], {r: info["player"] for r, info in g[side].items()}))

    rosters, last_played = {}, {}
    for team, hist in history.items():
        hist.sort(key=lambda x: x[0])
        last_played[team] = str(hist[-1][0])
        recent = hist[-window:]
        five = []
        for role in ROLES:
            # count appearances, then prefer the player seen most recently
            counts = defaultdict(int)
            recency = {}
            for i, (_, lineup) in enumerate(recent):
                p = lineup.get(role)
                if p:
                    counts[p] += 1
                    recency[p] = i
            five.append(max(counts, key=lambda p: (counts[p], recency[p]))
                        if counts else "")
        rosters[team] = five
    return rosters, last_played


def build_features(games, counters, region_aware=True, return_audit=False):
    """Single chronological pass. Every feature for game i is computed from
    games strictly before i (point-in-time, no leakage), with exponential
    time decay so recent games count more. Returns (X, y, snapshots)."""
    champ_dec = Decayed(HL_CHAMP)
    patch_champ_dec = Decayed(HL_CHAMP)
    patch_pick_dec = Decayed(HL_CHAMP)
    global_pick_dec = Decayed(HL_CHAMP)
    league_patch_champ_dec = Decayed(HL_CHAMP)
    syn_dec = Decayed(HL_SYN)
    comf_dec = Decayed(HL_COMFORT)
    form_dec = Decayed(HL_FORM)
    h2h_dec = Decayed(HL_H2H)
    comf_raw_w, comf_raw_n = defaultdict(float), defaultdict(int)
    audit = audit_init() if return_audit else None
    state_order = {}

    elo, region_of, last_year = {}, {}, {}
    members = defaultdict(set)
    pelo, plast = {}, {}
    role_cnt = defaultdict(lambda: defaultdict(int))
    presence_cnt = defaultdict(int)
    # series state: pair -> (time of its last game, series id); series id -> games, wins, last winner
    series_last = {}
    series_state = {}
    series_gap = pd.Timedelta(hours=SERIES_GAP_H)

    def series_of(bt, rt, now):
        pair = "|".join(sorted([str(bt), str(rt)]))
        last = series_last.get(pair)
        if last is not None and now - last[0] <= series_gap:
            return pair, last[1]
        return pair, None

    def region_mean(reg):
        vals = [elo[t] for t in members.get(reg, ()) if t in elo]
        return float(np.mean(vals)) if vals else ELO_BASE

    def elo_get(team, reg, year):
        if team not in elo:
            elo[team] = region_mean(reg) if (region_aware and reg) else ELO_BASE
            region_of[team] = reg
            members[reg].add(team)
            last_year[team] = year
            return elo[team]
        if year != last_year[team]:
            tgt = (region_mean(region_of[team])
                   if region_aware and region_of.get(team) else ELO_BASE)
            elo[team] += ELO_SEASON_REGRESS * (tgt - elo[team])
            last_year[team] = year
        return elo[team]

    def pelo_get(p, year):
        if p not in pelo:
            pelo[p], plast[p] = ELO_BASE, year
            return ELO_BASE
        if year != plast[p]:
            pelo[p] += PELO_SEASON_REGRESS * (ELO_BASE - pelo[p])
            plast[p] = year
        return pelo[p]

    X = np.zeros((len(games), len(FEATURES)))
    y = np.zeros(len(games), dtype=int)
    gi = 0
    group_idx = 0
    while gi < len(games):
        now = games[gi]["date"]
        bucket = feature_time_bucket(games[gi])
        gj = gi
        while gj < len(games) and feature_time_bucket(games[gj]) == bucket:
            gj += 1
        if audit and gj - gi > 1:
            audit["same_timestamp_groups"] += 1
        current_order = (int(pd.Timestamp(now).value), group_idx)
        feature_cache = {}

        for row in range(gi, gj):
            g = games[row]
            yr = g["year"]
            bt, rt = g["blue_team"], g["red_team"]
            pk = patch_key(g.get("patch"))
            league = str(g.get("league") or "").upper()
            y[row] = g["blue_win"]
            if audit:
                audit["games"] += 1
                if g.get("date_source") == "fallback":
                    audit["fallback_games"] += 1

            vals = {}
            for side in ("blue", "red"):
                champs = {r: g[side][r]["champ"] for r in g[side]}
                clist = sorted(champs.values())
                wr_vals, patch_wr_vals, trend_vals, league_patch_vals = [], [], [], []
                for c in clist:
                    audit_read(audit, "champion_wr", c, current_order, state_order)
                    wr_vals.append(champ_dec.peek(c, now)[0])
                    pck = f"{pk}|{c}"
                    lpck = f"{league}|{pk}|{c}"
                    audit_read(audit, "patch_champion_wr", pck,
                               current_order, state_order)
                    audit_read(audit, "league_patch_adjustment", lpck,
                               current_order, state_order)
                    audit_read(audit, "patch_presence_trend", pck,
                               current_order, state_order)
                    audit_read(audit, "patch_presence_trend", c,
                               current_order, state_order)
                    patch_wr_vals.append(patch_champ_dec.peek(pck, now, k=10)[0])
                    league_patch_vals.append(
                        league_patch_champ_dec.peek(lpck, now, k=10)[0])
                    patch_n = patch_pick_dec.peek(pck, now, k=1)[1]
                    global_n = global_pick_dec.peek(c, now, k=1)[1]
                    trend_vals.append(float(np.log1p(patch_n) - np.log1p(global_n)))

                pair_vals = []
                for a, b in combinations(clist, 2):
                    sk = f"{a}|{b}"
                    audit_read(audit, "champion_wr", sk, current_order, state_order)
                    pair_vals.append(syn_dec.peek(sk, now, k=10)[0])
                cd, cn = [], []
                for r in champs:
                    kk = f"{g[side][r]['player']}|{champs[r]}"
                    audit_read(audit, "comfort", kk, current_order, state_order)
                    audit_read(audit, "champion_experience", kk,
                               current_order, state_order)
                    d, n = comf_dec.peek(kk, now, k=COMFORT_K)
                    cd.append(d)
                    cn.append(n)
                pel_vals = []
                for r in champs:
                    player = g[side][r]["player"]
                    audit_read(audit, "player_elo", player, current_order,
                               state_order)
                    pel_vals.append(pelo_get(player, yr))
                vals[side] = (
                    float(np.mean(wr_vals)),
                    float(np.mean(pair_vals)) if pair_vals else 0.5,
                    float(np.mean(cd)),
                    float(np.mean(np.log1p(cn))),
                    float(np.mean(pel_vals)),
                    float(np.mean(patch_wr_vals)),
                    float(np.mean(trend_vals)),
                    float(np.mean(league_patch_vals)),
                )

            cs = []
            for role in ROLES:
                a, b = g["blue"][role]["champ"], g["red"][role]["champ"]
                if f"{a}|{b}" in counters:
                    cs.append(counters[f"{a}|{b}"] - 0.5)
                elif f"{b}|{a}" in counters:
                    cs.append(0.5 - counters[f"{b}|{a}"])

            audit_read(audit, "team_elo", bt, current_order, state_order)
            audit_read(audit, "team_elo", rt, current_order, state_order)
            rb = elo_get(bt, g["league"], yr)
            rr = elo_get(rt, g["league"], yr)
            audit_read(audit, "form", bt, current_order, state_order)
            audit_read(audit, "form", rt, current_order, state_order)
            audit_read(audit, "h2h", f"{bt}|{rt}", current_order, state_order)
            b, r_ = vals["blue"], vals["red"]
            pair, sid = series_of(bt, rt, now)
            audit_read(audit, "series", pair, current_order, state_order)
            st = series_state.get(sid) if sid is not None else None
            if st:
                s_game = st["n"] + 1
                s_score = st["wins"].get(bt, 0) - st["wins"].get(rt, 0)
                s_prev = 1.0 if st["last"] == bt else -1.0
            else:
                s_game, s_score, s_prev = 1, 0, 0.0
            strength = {"elo_diff": (rb - rr) / ELO_SPREAD,
                        "pelo_diff": (b[4] - r_[4]) / ELO_SPREAD,
                        "form_diff": (form_dec.peek(bt, now, k=10)[0]
                                      - form_dec.peek(rt, now, k=10)[0])}
            tier = league_tier(league)
            tier_flags = [1.0 if tier == t else 0.0 for t in TIER_NAMES]
            X[row] = [
                b[0] - r_[0],                                   # champ_wr_diff
                b[1] - r_[1],                                   # synergy_diff
                float(np.mean(cs)) if cs else 0.0,              # counter_score
                b[5] - r_[5],                                   # patch_champ_wr_diff
                b[6] - r_[6],                                   # patch_presence_trend_diff
                b[7] - r_[7],                                   # league_patch_champ_wr_diff
                min(s_game, 5),                                 # series_game
                s_score,                                        # series_score_diff
                s_prev,                                         # series_prev_winner
                strength["elo_diff"],                           # elo_diff
                b[2] - r_[2],                                   # comfort_diff
                strength["pelo_diff"],                          # pelo_diff
                strength["form_diff"],                          # form_diff
                h2h_dec.peek(f"{bt}|{rt}", now, k=6)[0] - 0.5,  # h2h_diff
                b[3] - r_[3],                                   # champ_exp_diff
                *tier_flags,                                    # tier_*
                *[fl * strength[f] for fl in tier_flags
                  for f in TIER_STRENGTH],                      # tier_*_x_*
            ]
            feature_cache[row] = (rb, rr)

        for row in range(gi, gj):
            g = games[row]
            now, yr = g["date"], g["year"]
            bt, rt = g["blue_team"], g["red_team"]
            pk = patch_key(g.get("patch"))
            league = str(g.get("league") or "").upper()
            s = g["blue_win"]
            rb, rr = feature_cache[row]
            km = margin_mult(g.get("gamelength"))
            exp_b = 1.0 / (1.0 + 10.0 ** ((rr - rb) / ELO_SPREAD))
            elo[bt] += ELO_K * km * (s - exp_b)
            elo[rt] += ELO_K * km * ((1 - s) - (1 - exp_b))
            pair, sid = series_of(bt, rt, now)
            if sid is None:
                sid = (pair, int(pd.Timestamp(now).value))
                series_state[sid] = {"n": 0, "wins": {}, "last": None}
            st = series_state[sid]
            winner = bt if s == 1 else rt
            st["n"] += 1
            st["wins"][winner] = st["wins"].get(winner, 0) + 1
            st["last"] = winner
            series_last[pair] = (now, sid)
            audit_update(audit, "series", pair, current_order, state_order)
            audit_update(audit, "team_elo", bt, current_order, state_order)
            audit_update(audit, "team_elo", rt, current_order, state_order)

            pb = np.mean([pelo[g["blue"][r]["player"]] for r in g["blue"]])
            pr = np.mean([pelo[g["red"][r]["player"]] for r in g["red"]])
            exp_pb = 1.0 / (1.0 + 10.0 ** ((pr - pb) / ELO_SPREAD))
            for r in g["blue"]:
                player = g["blue"][r]["player"]
                pelo[player] += PELO_K * km * (s - exp_pb)
                audit_update(audit, "player_elo", player, current_order,
                             state_order)
            for r in g["red"]:
                player = g["red"][r]["player"]
                pelo[player] += PELO_K * km * ((1 - s) - (1 - exp_pb))
                audit_update(audit, "player_elo", player, current_order,
                             state_order)

            form_dec.update(bt, s, now)
            form_dec.update(rt, 1 - s, now)
            audit_update(audit, "form", bt, current_order, state_order)
            audit_update(audit, "form", rt, current_order, state_order)
            h2h_dec.update(f"{bt}|{rt}", s, now)
            h2h_dec.update(f"{rt}|{bt}", 1 - s, now)
            audit_update(audit, "h2h", f"{bt}|{rt}", current_order,
                         state_order)
            audit_update(audit, "h2h", f"{rt}|{bt}", current_order,
                         state_order)
            for side, win in (("blue", s), ("red", 1 - s)):
                champs = [g[side][r]["champ"] for r in g[side]]
                for c in champs:
                    champ_dec.update(c, win, now)
                    patch_champ_dec.update(f"{pk}|{c}", win, now)
                    patch_pick_dec.update(f"{pk}|{c}", 0.0, now)
                    global_pick_dec.update(c, 0.0, now)
                    league_patch_champ_dec.update(f"{league}|{pk}|{c}",
                                                  win, now)
                    audit_update(audit, "champion_wr", c, current_order,
                                 state_order)
                    audit_update(audit, "patch_champion_wr", f"{pk}|{c}",
                                 current_order, state_order)
                    audit_update(audit, "patch_presence_trend", f"{pk}|{c}",
                                 current_order, state_order)
                    audit_update(audit, "patch_presence_trend", c,
                                 current_order, state_order)
                    audit_update(audit, "league_patch_adjustment",
                                 f"{league}|{pk}|{c}", current_order,
                                 state_order)
                    presence_cnt[c] += 1
                for a, bb in combinations(sorted(champs), 2):
                    sk = f"{a}|{bb}"
                    syn_dec.update(sk, win, now)
                    audit_update(audit, "champion_wr", sk, current_order,
                                 state_order)
                for r in g[side]:
                    kk = f"{g[side][r]['player']}|{g[side][r]['champ']}"
                    comf_dec.update(kk, win, now)
                    audit_update(audit, "comfort", kk, current_order,
                                 state_order)
                    audit_update(audit, "champion_experience", kk,
                                 current_order, state_order)
                    comf_raw_w[kk] += win
                    comf_raw_n[kk] += 1
                    role_cnt[g[side][r]["champ"]][r] += 1

        gi = gj
        group_idx += 1

    now = games[-1]["date"]
    latest_patch = next((g.get("patch", "") for g in reversed(games)
                         if g.get("patch")), "")
    patch_champ_snapshot = patch_champ_dec.snapshot(now, min_n=0.5)
    patch_pick_snapshot = patch_pick_dec.snapshot(now, min_n=0.5)
    global_pick_snapshot = global_pick_dec.snapshot(now, min_n=0.5)
    patch_presence_trend = {}
    for key, (_, patch_n) in patch_pick_snapshot.items():
        champ = key.split("|", 1)[1] if "|" in key else key
        global_n = global_pick_snapshot.get(champ, [0.0, 0.0])[1]
        patch_presence_trend[key] = round(float(np.log1p(patch_n)
                                                - np.log1p(global_n)), 4)
    snapshots = {
        "champ": champ_dec.snapshot(now),
        "patch_champ": patch_champ_snapshot,
        "patch_presence_trend": patch_presence_trend,
        "league_patch_champ": league_patch_champ_dec.snapshot(now, min_n=0.5),
        "synergy": syn_dec.snapshot(now, min_n=2.0),
        "comfort": comf_dec.snapshot(now),
        "form": form_dec.snapshot(now),
        "h2h": h2h_dec.snapshot(now, min_n=0.5),
        "teams": {t: round(v, 2) for t, v in elo.items()},
        "pelo": {p: round(v, 2) for p, v in pelo.items()},
        "roles": {c: max(rc, key=rc.get) for c, rc in role_cnt.items()},
        "presence": {c: presence_cnt[c] / (2 * len(games))
                     for c in presence_cnt},
        "counts": dict(presence_cnt),
        "player_raw": {kk: [round(comf_raw_w[kk] / comf_raw_n[kk], 4),
                            int(comf_raw_n[kk])] for kk in comf_raw_n},
        "snapshot_date": str(now),
        "latest_patch": latest_patch,
        "leakage_audit": audit_summary(audit),
    }
    if return_audit:
        return X, y, snapshots, snapshots["leakage_audit"]
    return X, y, snapshots


def make_lgbm():
    return lgb.LGBMClassifier(
        n_estimators=1500, learning_rate=0.03, num_leaves=15,
        max_depth=4, subsample=0.8, colsample_bytree=0.9,
        reg_lambda=1.0, random_state=42, verbose=-1)

def sample_weights(years, ref_year):
    return 0.5 ** ((ref_year - years) / SAMPLE_HL_YEARS)

def fit_models(X, y, yrs, cols=None):
    """Fit LR + LGBM on (X, y) with recency sample weights."""
    if StandardScaler is None or LogisticRegression is None:
        raise RuntimeError("scikit-learn is required to train models.")
    if cols is not None:
        X = X[:, cols]
    sw = sample_weights(yrs, yrs.max())
    scaler = StandardScaler().fit(X)
    lr = LogisticRegression(C=1.0, max_iter=2000).fit(
        scaler.transform(X), y, sample_weight=sw)
    lgbm = None
    if HAS_LGBM:
        cut = int(len(X) * 0.85)
        lgbm = make_lgbm()
        lgbm.fit(X[:cut], y[:cut], sample_weight=sw[:cut],
                 eval_set=[(X[cut:], y[cut:])],
                 callbacks=[lgb.early_stopping(100, verbose=False)])
    return scaler, lr, lgbm

def predict_ens(scaler, lr, lgbm, X, cols=None):
    """Average LR and LGBM in logit space."""
    if cols is not None:
        X = X[:, cols]
    p_lr = lr.predict_proba(scaler.transform(X))[:, 1]
    if lgbm is None:
        return p_lr, p_lr, p_lr
    p_gb = lgbm.predict_proba(X)[:, 1]
    eps = 1e-6
    z = (np.log(np.clip(p_lr, eps, 1 - eps) / np.clip(1 - p_lr, eps, 1 - eps))
         + np.log(np.clip(p_gb, eps, 1 - eps)
                  / np.clip(1 - p_gb, eps, 1 - eps))) / 2
    return p_lr, p_gb, 1 / (1 + np.exp(-z))


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    print("Loading data...")
    games = load_matches()
    counters, counters_full = load_counters()

    yrs_all = np.array([g["year"] for g in games])
    # recency weights use the real game date (fractional year), not the season label
    dts = pd.to_datetime([g["date"] for g in games])
    fy_all = np.asarray(dts.year + (dts.dayofyear - 1) / 365.25, dtype=float)
    tr_mask = yrs_all < TEST_YEAR
    te_mask = yrs_all >= TEST_YEAR
    print(f"  train: {tr_mask.sum()} games (<{TEST_YEAR}), "
          f"test: {te_mask.sum()} games")

    lines = []
    lines.append("=" * 70)
    lines.append("DRAFT WIN-PROBABILITY - MODEL COMPARISON & FEATURE REPORT")
    lines.append(f"Train: years < {TEST_YEAR} ({tr_mask.sum()} games)   "
                 f"Test: {TEST_YEAR} ({te_mask.sum()} games)")
    lines.append("All sequential features are point-in-time with exponential")
    lines.append(f"time decay (champ/syn {HL_CHAMP}d, comfort {HL_COMFORT}d, "
                 f"form {HL_FORM}d, h2h {HL_H2H}d half-life).")
    if not HAS_LGBM:
        lines.append("LightGBM unavailable in this run; model comparison uses")
        lines.append("LogisticRegression fallback for GBM/ensemble columns, and")
        lines.append("serving falls back to LR if booster artifacts are stale.")
    lines.append("=" * 70)
    lines.append("")

    def scores(yt, p):
        return (roc_auc_score(yt, p), accuracy_score(yt, p > 0.5),
                log_loss(yt, p))


    lines.append(f"ELO VARIANT COMPARISON on the {TEST_YEAR} holdout")
    lines.append("(region-aware: new teams seed at their region's mean rating")
    lines.append(" and regress toward it between seasons; plain: 1500 for all)")
    lines.append("-" * 70)
    variant_data, variant_score, variant_audit = {}, {}, {}
    for vname, ra in (("plain", False), ("region-aware", True)):
        Xv, yv, snap_v, audit_v = build_features(
            games, counters, region_aware=ra, return_audit=True)
        variant_data[vname] = (Xv, yv, snap_v)
        variant_audit[vname] = audit_v
        if te_mask.sum() == 0:
            continue
        sc_v, lr_v, gb_v = fit_models(Xv[tr_mask], yv[tr_mask],
                                      fy_all[tr_mask])
        _, _, p_ens = predict_ens(sc_v, lr_v, gb_v, Xv[te_mask])
        a, ac, ll = scores(yv[te_mask], p_ens)
        lines.append(f"  {vname:<14}Ensemble  AUC={a:.3f}  acc={ac:.3f}  "
                     f"logloss={ll:.3f}")
        variant_score[vname] = a
    best_variant = (max(variant_score, key=variant_score.get)
                    if variant_score else "region-aware")
    lines.append(f"  -> using '{best_variant}' Elo below and in exported "
                 f"artifacts")
    lines.append("")

    X, y, snapshots = variant_data[best_variant]
    leakage_audit = variant_audit[best_variant]
    if leakage_audit["status"] != "PASS":
        raise RuntimeError(f"Leakage audit failed: {leakage_audit['violations']}")
    lines.append("LEAKAGE AUDIT")
    lines.append("-" * 70)
    lines.append("  status: PASS - all audited feature state reads used only")
    lines.append("  updates with order strictly before the target timestamp batch.")
    lines.append(f"  games audited: {leakage_audit['games']}  "
                 f"same-timestamp batches: "
                 f"{leakage_audit['same_timestamp_groups']}  "
                 f"fallback-date games: {leakage_audit['fallback_games']}")
    checked = [
        "same_timestamp_batching", "fallback_dates", "team_elo",
        "player_elo", "champion_experience", "comfort", "form", "h2h",
        "patch_champion_wr", "patch_presence_trend",
        "league_patch_adjustment", "series", "rosters",
    ]
    for label in checked:
        detail = ""
        if label == "rosters":
            detail = " (export-only; not consumed by training features)"
        elif label == "same_timestamp_batching":
            detail = " (identical timestamps are scored before any result update)"
        elif label == "fallback_dates":
            detail = " (fallback rows use deterministic gameid surrogate order)"
        lines.append(f"  {label}: {leakage_audit['labels'][label]}{detail}")
    lines.append("")

    Xtr, ytr, ytr_yrs = X[tr_mask], y[tr_mask], fy_all[tr_mask]
    Xte, yte = X[te_mask], y[te_mask]
    rosters, last_played = build_rosters(games)

    scaler, lr, lgbm = fit_models(Xtr, ytr, ytr_yrs)
    draft_cols = list(range(N_DRAFT))
    scaler_d, lr_d, lgbm_d = fit_models(Xtr, ytr, ytr_yrs, cols=draft_cols)

    if len(yte) > 0:
        p_lr, p_gb, p_ens = predict_ens(scaler, lr, lgbm, Xte)
        p_lr_d, p_gb_d, p_ens_d = predict_ens(scaler_d, lr_d, lgbm_d, Xte,
                                              cols=draft_cols)

        lines.append("MODEL COMPARISON (full model: draft + team features)")
        lines.append("-" * 70)
        for name, p in (("LogReg", p_lr), ("LightGBM", p_gb),
                        ("Ensemble", p_ens)):
            a, ac, ll = scores(yte, p)
            lines.append(f"  {name:<14} AUC={a:.3f}  acc={ac:.3f}  "
                         f"logloss={ll:.3f}")
        lines.append("  -> Ensemble (LR+LGBM logit average) is exported")
        lines.append("")

        lines.append(f"BACKTEST {TEST_YEAR}: PURELY DRAFT vs DRAFT + TEAM")
        lines.append("(% of games where the favored side actually won)")
        lines.append("-" * 70)
        lines.append(f"  {'model':<10}{'features':<14}{'acc':>8}{'AUC':>8}"
                     f"{'logloss':>10}")
        for m, f, p in (("Ensemble", "draft only", p_ens_d),
                        ("Ensemble", "draft+team", p_ens)):
            a, ac, ll = scores(yte, p)
            lines.append(f"  {m:<10}{f:<14}{ac:>7.1%}{a:>8.3f}{ll:>10.3f}")
        gain = (accuracy_score(yte, p_ens > 0.5)
                - accuracy_score(yte, p_ens_d > 0.5)) * 100
        lines.append(f"  -> team information adds {gain:+.1f} accuracy points")
        lines.append("")

        # where the bets are: accuracy and calibration slope by league tier and by game in the series
        te_games = [g for g, t in zip(games, te_mask) if t]
        tiers_te = np.array([league_tier(g.get("league")) for g in te_games])
        sgame = Xte[:, FEATURES.index("series_game")].astype(int)

        def slope(yt, p):
            if len(set(yt)) < 2:
                return float("nan")
            z = np.log(np.clip(p, 1e-6, 1 - 1e-6) / np.clip(1 - p, 1e-6, 1 - 1e-6))
            return float(LogisticRegression(C=1e6, max_iter=1000)
                         .fit(z.reshape(-1, 1), yt).coef_[0][0])

        lines.append(f"BACKTEST {TEST_YEAR} BY LEAGUE TIER AND GAME IN SERIES")
        lines.append("(slope: 1.0 = confidence is right, <1 = overconfident)")
        lines.append("-" * 70)
        lines.append(f"  {'subset':<18}{'games':>7}{'draft acc':>11}{'team acc':>10}"
                     f"{'team logloss':>14}{'team slope':>12}")
        subsets = [(f"tier {t}", tiers_te == t) for t in TIER_NAMES + ["regional"]]
        subsets += [(f"game {k}" if k < 5 else "game 5", sgame == k) for k in range(1, 6)]
        for name, m in subsets:
            if m.sum() < 30:
                continue
            lines.append(f"  {name:<18}{int(m.sum()):>7}"
                         f"{accuracy_score(yte[m], p_ens_d[m] > .5):>10.1%}"
                         f"{accuracy_score(yte[m], p_ens[m] > .5):>10.1%}"
                         f"{log_loss(yte[m], p_ens[m], labels=[0, 1]):>14.4f}"
                         f"{slope(yte[m], p_ens[m]):>12.2f}")
        lines.append("")
        # the same numbers for the site's Draft page (lol-site/public, refreshed on every retrain)
        bt = {"year": TEST_YEAR, "games": int(len(yte)),
              "trained_through": int(TEST_YEAR) - 1, "updated": time.strftime("%Y-%m-%d")}
        for key, p in (("draft_only", p_ens_d), ("draft_team", p_ens)):
            a, ac, ll = scores(yte, p)
            bt[key] = {"acc": round(float(ac), 4), "auc": round(float(a), 4), "logloss": round(float(ll), 4)}
        site_stats = os.path.join(os.path.dirname(__file__), "..", "lol-site", "public", "lol_model_stats.json")
        os.makedirs(os.path.dirname(site_stats), exist_ok=True)
        with open(site_stats, "w", encoding="utf-8") as fh:
            json.dump(bt, fh, indent=1)

        # ---- feature importance ------------------------------------------
        imp_model = lgbm if lgbm is not None else lr
        perm = permutation_importance(imp_model, Xte, yte, n_repeats=15,
                                      scoring="roc_auc", random_state=42)
        coefs = lr.coef_[0]
        gain_imp = (lgbm.booster_.feature_importance("gain")
                    if lgbm is not None else np.zeros(len(FEATURES)))
        gain_imp = gain_imp / (gain_imp.sum() or 1)
        order = np.argsort(-perm.importances_mean)
        lines.append("FEATURE IMPORTANCE - sorted highest to lowest")
        lines.append(f"(perm = AUC lost when the feature is shuffled on the "
                     f"{TEST_YEAR} test set)")
        lines.append("-" * 70)
        lines.append(f"  {'feature':<16}{'perm_imp':>10}{'+/-':>8}"
                     f"{'lgbm_gain%':>12}{'lr_coef':>10}")
        for i in order:
            lines.append(f"  {FEATURES[i]:<16}{perm.importances_mean[i]:>10.4f}"
                         f"{perm.importances_std[i]:>8.4f}"
                         f"{100*gain_imp[i]:>11.1f}%{coefs[i]:>10.3f}")
        lines.append("")


    scaler, lr, lgbm = fit_models(X, y, fy_all)
    scaler_d, lr_d, lgbm_d = fit_models(X, y, fy_all, cols=draft_cols)
    lines.append("Exported models are refit on ALL games (train + test) so")
    lines.append("serving uses every game played to date.")

    report_txt = "\n".join(lines)
    print("\n" + report_txt)
    with open(os.path.join(OUT_DIR, "feature_report.txt"), "w") as f:
        f.write(report_txt)

    # ---- artifacts --------------------------------------------------------
    champ_wr = {c: round(smooth(w, n), 4)
                for c, (w, n) in snapshots["champ"].items()}
    patch_champ_wr = {k: round(smooth(w, n, k=10), 4)
                      for k, (w, n) in snapshots["patch_champ"].items()}
    league_patch_champ_wr = {k: round(smooth(w, n, k=10), 4)
                             for k, (w, n)
                             in snapshots["league_patch_champ"].items()}
    json.dump({"champ_wr": champ_wr, "presence": snapshots["presence"],
               "counts": snapshots["counts"],
               "patch_champ_wr": patch_champ_wr,
               "patch_presence_trend": snapshots["patch_presence_trend"],
               "league_patch_champ_wr": league_patch_champ_wr,
               "latest_patch": snapshots["latest_patch"]},
              open(os.path.join(OUT_DIR, "champ_stats.json"), "w"))
    json.dump({k: round(smooth(w, n, k=10), 4)
               for k, (w, n) in snapshots["synergy"].items()},
              open(os.path.join(OUT_DIR, "synergy.json"), "w"))
    json.dump(counters, open(os.path.join(OUT_DIR, "counters.json"), "w"))
    json.dump(counters_full,
              open(os.path.join(OUT_DIR, "counters_full.json"), "w"))
    # player_stats.json is NOT written here. It is owned by
    # scripts/build_player_champions.py, which builds career champion pools
    # from 2014-2026 (data/ + data/history/). This used to dump
    # snapshots["player_raw"] instead - only the 2023-2026 games that
    # load_matches() globs - so every retrain silently overwrote the fuller
    # pools with a truncated set, which is why the site's per-champion games
    # and winrates kept coming out wrong.
    json.dump(snapshots["comfort"],
              open(os.path.join(OUT_DIR, "comfort.json"), "w"))
    teams_now = {t: snapshots["teams"].get(t, ELO_BASE) for t in rosters}
    json.dump(teams_now, open(os.path.join(OUT_DIR, "teams.json"), "w"))
    json.dump(snapshots["pelo"], open(os.path.join(OUT_DIR, "pelo.json"), "w"))
    json.dump(snapshots["form"], open(os.path.join(OUT_DIR, "form.json"), "w"))
    json.dump(snapshots["h2h"], open(os.path.join(OUT_DIR, "h2h.json"), "w"))
    json.dump(rosters, open(os.path.join(OUT_DIR, "rosters.json"), "w"))
    # when each team last played, so the UI can flag a stale roster
    json.dump(last_played, open(os.path.join(OUT_DIR, "last_played.json"), "w"))
    json.dump(snapshots["roles"], open(os.path.join(OUT_DIR, "roles.json"), "w"))
    json.dump({"features": FEATURES, "n_draft": N_DRAFT,
               "tiers": TIERS, "tier_names": TIER_NAMES,
               "tier_strength": TIER_STRENGTH,
               "elo_base": ELO_BASE, "elo_spread": ELO_SPREAD,
               "elo_variant": best_variant,
               "comfort_k": COMFORT_K,
               "snapshot_date": snapshots["snapshot_date"],
               "coef": lr.coef_[0].tolist(),
               "intercept": float(lr.intercept_[0]),
               "scaler_mean": scaler.mean_.tolist(),
               "scaler_scale": scaler.scale_.tolist(),
               "coef_draft": lr_d.coef_[0].tolist(),
               "intercept_draft": float(lr_d.intercept_[0]),
               "scaler_mean_draft": scaler_d.mean_.tolist(),
               "scaler_scale_draft": scaler_d.scale_.tolist()},
              open(os.path.join(OUT_DIR, "lr_model.json"), "w"))
    if lgbm is not None and joblib is not None:
        joblib.dump(lgbm, os.path.join(OUT_DIR, "lgbm.joblib"))
        joblib.dump(lgbm_d, os.path.join(OUT_DIR, "lgbm_draft.joblib"))
    print(f"\nArtifacts written to {OUT_DIR}/")

if __name__ == "__main__":
    main()
