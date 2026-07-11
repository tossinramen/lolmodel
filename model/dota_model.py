import json
import math
import os
import sys
from collections import defaultdict, deque
from itertools import combinations, product

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, log_loss, roc_auc_score
from sklearn.preprocessing import StandardScaler


if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

try:
    import lightgbm as lgb
    HAS_LGBM = True
except ImportError:
    HAS_LGBM = False
    print("WARNING: lightgbm not installed - run `pip install lightgbm`.")

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
DATA_DIR = os.path.join(ROOT_DIR, "dota-data")
OUT_DIR = os.path.join(ROOT_DIR, "dota_model", "artifacts")

MATCH_FILE = os.path.join(DATA_DIR, "massive_pro_dataset.csv")
HERO_FILE = os.path.join(DATA_DIR, "hero_meta_stats.csv")
META_FILE = os.path.join(DATA_DIR, "match_meta.csv")
PLAYERS_FILE = os.path.join(DATA_DIR, "players_meta.csv")
SOLOQ_FILE = os.path.join(DATA_DIR, "soloq_matchups.json")

TEST_FRAC = 0.15
MIN_DURATION = 600
SMOOTH_GAMES = 25
MIN_PAIR_GAMES = 8
MIN_COUNTER_GAMES = 10
BAD_TEAMS = {"", "unknown", "nan", "none"}
GENERIC_NAMES = {"ss", ".", "..", "-", "--", "chad", "impact", "hint", "yvs",
                 "smurf", "player", "pos5", "pos4", "carry", "mid", ""}


RECENCY_HALF_LIFE_DAYS = 180    
TIER1_WEIGHT = 3.0            
ELO_BASE = 1500.0
ELO_SPREAD = 400.0
ELO_K = 32.0
ELO_INACTIVITY_DAYS = 150     
ELO_INACTIVITY_SHRINK = 0.75     


# soloq_counter_score dropped too: once counter tables became properly
# recency-weighted, pub matchup data flipped to strongly negative perm
# importance (pub counters contradict pro counters).
DRAFT_FEATURES = [
    "presence_diff", "synergy_diff", "counter_score", "pub_wr_diff",
]
TEAM_FEATURES = [
    "elo_diff", "pelo_diff", "team_wr_diff", "form_diff", "h2h_diff",
    "comfort_diff",
]
FEATURES = DRAFT_FEATURES + TEAM_FEATURES
N_DRAFT = len(DRAFT_FEATURES)
PLAYER_ELO_K = 20.0
FORM_WINDOW = 20


TIER1_PATTERNS = [
    ("vpprodigy", False), ("prodigy", False),     
    ("virtuspro", False), ("vp", True),
    ("lgd", False), ("parivision", False), ("aurora", False),
    ("liquid", False), ("yandex", False), ("falcon", False),
    ("spirit", False), ("betboom", False), ("tundra", False),
    ("natusvincere", False), ("navi", True), ("mouz", False),
    ("xtremegaming", False), ("extremegaming", False), ("xtreme", False),
    ("og", True), ("nigma", False), ("1win", False),
    ("powerrangers", False), ("vicigaming", False), ("vici", False),
    ("gamerlegion", False), ("playtime", False), ("l1ga", False),
    ("pipsqueak", False), ("yellowsubmarine", False), ("rekonix", False),
    ("zerotenacity", False), ("glyph", False), ("gylph", False),
    ("lynx", False), ("nemesis", False), ("nemiga", False),
    ("modus", False), ("yakult", False),
]


def norm_team(t):
    return "".join(c for c in str(t).lower() if c.isalnum())


def is_tier1(team):
    n = norm_team(team)
    if not n:
        return False
    for pat, exact in TIER1_PATTERNS:
        if (exact and n == pat) or (not exact and pat in n):
            return True
    return False


def smooth(wins, games, prior=0.5, k=SMOOTH_GAMES):
    return (wins + prior * k) / (games + k)


def team_ok(t):
    return isinstance(t, str) and t.strip().lower() not in BAD_TEAMS




def load_heroes():
    if not os.path.exists(HERO_FILE):
        sys.exit(f"Missing {HERO_FILE}")
    df = pd.read_csv(HERO_FILE)
    heroes = {}
    for _, r in df.iterrows():
        hid = int(r["id"])
        pub_pick = float(r.get("pub_pick", 0) or 0)
        pub_win = float(r.get("pub_win", 0) or 0)
        hs_pick = sum(float(r.get(f"{b}_pick", 0) or 0) for b in (6, 7, 8))
        hs_win = sum(float(r.get(f"{b}_win", 0) or 0) for b in (6, 7, 8))
        heroes[hid] = {
            "id": hid, "name": str(r["localized_name"]),
            "img": str(r.get("img", "")), "icon": str(r.get("icon", "")),
            "attr": str(r.get("primary_attr", "all")),
            "roles": str(r.get("roles", "")),
            "pub_wr": smooth(pub_win, pub_pick, k=200),
            "hs_wr": smooth(hs_win, hs_pick, k=200),
            "pro_wr_meta": smooth(float(r.get("pro_win", 0) or 0),
                                  float(r.get("pro_pick", 0) or 0), k=10),
            "pro_ban": float(r.get("pro_ban", 0) or 0),
        }
    print(f"  loaded {len(heroes)} heroes")
    return heroes


def load_enrichment():
    """match_id -> (start_time, patch);  (match_id, hero) -> account_id."""
    meta, accounts = {}, {}
    if os.path.exists(META_FILE):
        df = pd.read_csv(META_FILE)
        for _, r in df.iterrows():
            mid = int(r["match_id"])
            st = r.get("start_time")
            patch = r.get("patch")
            meta[mid] = (
                int(st) if pd.notna(st) else None,
                str(patch) if pd.notna(patch) else None,
            )
        print(f"  loaded start_time/patch for {len(meta)} matches")
    else:
        print("  NOTE: match_meta.csv missing -> run fetch_opendota.py "
              "(falling back to match_id ordering, no recency decay)")

    if os.path.exists(PLAYERS_FILE):
        df = pd.read_csv(PLAYERS_FILE)
        for _, r in df.iterrows():
            aid = r.get("account_id")
            if pd.notna(aid):
                accounts[(int(r["match_id"]), int(r["hero_id"]))] = int(aid)
        print(f"  loaded {len(accounts)} account_id mappings")
    else:
        print("  NOTE: players_meta.csv missing -> comfort falls back to "
              "player names")
    return meta, accounts


def load_soloq():
    """hero -> vs_hero -> smoothed pub winrate."""
    if not os.path.exists(SOLOQ_FILE):
        print("  NOTE: soloq_matchups.json missing -> soloq_counter_score=0")
        return {}
    with open(SOLOQ_FILE) as f:
        raw = json.load(f)
    table = {}
    for a, row in raw.items():
        table[int(a)] = {int(b): smooth(w, g, k=100)
                         for b, (w, g) in row.items() if g >= 50}
    print(f"  loaded soloq matchups for {len(table)} heroes")
    return table


def load_matches(heroes, meta, accounts):
    if not os.path.exists(MATCH_FILE):
        sys.exit(f"Missing {MATCH_FILE}")
    df = pd.read_csv(MATCH_FILE, low_memory=False)
    games, skipped = [], 0
    for _, row in df.iterrows():
        try:
            dur = float(row.get("duration", 0) or 0)
            if dur and dur < MIN_DURATION:
                skipped += 1
                continue
            mid = int(row["match_id"])
            st, patch = meta.get(mid, (None, None))
            g = {
                "match_id": mid,
                "start_time": st,
                "patch": patch,
                "radiant_win": 1 if str(row["radiant_win"]).strip().lower()
                                    in ("true", "1") else 0,
                "radiant_team": str(row.get("radiant_team", "")).strip(),
                "dire_team": str(row.get("dire_team", "")).strip(),
                "radiant": [], "dire": [],
            }
            ok = True
            for side in ("radiant", "dire"):
                for i in range(1, 6):
                    hid = row.get(f"{side}_hero_{i}")
                    name = str(row.get(f"{side}_player_{i}", "")).strip()
                    if pd.isna(hid) or int(hid) not in heroes:
                        ok = False
                        break
                    hid = int(hid)
                    aid = accounts.get((mid, hid))
                    g[side].append({"hero": hid, "player": name,
                                    "aid": aid, "pkey": None})
                if not ok:
                    break
            if ok and len(g["radiant"]) == 5 and len(g["dire"]) == 5:
                g["tier1"] = is_tier1(g["radiant_team"]) or \
                             is_tier1(g["dire_team"])
                games.append(g)
            else:
                skipped += 1
        except (ValueError, TypeError):
            skipped += 1


    games.sort(key=lambda g: (g["start_time"] or 0, g["match_id"]))


    name_acc = defaultdict(lambda: defaultdict(int))
    for g in games:
        for side in ("radiant", "dire"):
            for p in g[side]:
                nm = p["player"].lower()
                if p["aid"] and nm and nm not in GENERIC_NAMES:
                    name_acc[nm][p["aid"]] += 1
    name_to_acc = {nm: max(accs, key=accs.get)
                   for nm, accs in name_acc.items()
                   if max(accs.values()) >= 3}
    n_aid = n_mapped = 0
    for g in games:
        for side in ("radiant", "dire"):
            for p in g[side]:
                nm = p["player"].lower()
                if p["aid"]:
                    p["pkey"] = str(p["aid"])
                    n_aid += 1
                elif nm in name_to_acc:
                    p["pkey"] = str(name_to_acc[nm])
                    n_mapped += 1
                else:
                    p["pkey"] = nm
    tot_p = 10 * len(games)
    have_time = sum(1 for g in games if g["start_time"])
    n_t1 = sum(1 for g in games if g["tier1"])
    print(f"  loaded {len(games)} games ({skipped} skipped) | "
          f"{have_time} with start_time | {n_t1} tier-1 games")
    print(f"  player identity: {n_aid}/{tot_p} via account_id, "
          f"{n_mapped} rescued via name->account map")
    return games


def game_weight(g, newest_ts):
    w = 1.0
    if g["start_time"] and newest_ts:
        age_days = max(0.0, (newest_ts - g["start_time"]) / 86400.0)
        w *= 0.5 ** (age_days / RECENCY_HALF_LIFE_DAYS)
    if g["tier1"]:
        w *= TIER1_WEIGHT
    return w



def build_hero_tables(train_games, newest_ts):
    wins, cnt = defaultdict(float), defaultdict(float)
    raw_cnt = defaultdict(int)
    pair_w, pair_n = defaultdict(float), defaultdict(float)
    pair_raw = defaultdict(int)
    ctr_w, ctr_n = defaultdict(float), defaultdict(float)
    ctr_raw = defaultdict(int)
    tot_w = 0.0

    for g in train_games:
        w = game_weight(g, newest_ts)
        tot_w += w
        rad = [p["hero"] for p in g["radiant"]]
        dire = [p["hero"] for p in g["dire"]]
        for side_heroes, win in ((rad, g["radiant_win"]),
                                 (dire, 1 - g["radiant_win"])):
            for h in side_heroes:
                wins[h] += w * win
                cnt[h] += w
                raw_cnt[h] += 1
            for a, b in combinations(sorted(side_heroes), 2):
                pair_w[(a, b)] += w * win
                pair_n[(a, b)] += w
                pair_raw[(a, b)] += 1
        for a, b in product(rad, dire):
            ctr_w[(a, b)] += w * g["radiant_win"]
            ctr_n[(a, b)] += w
            ctr_raw[(a, b)] += 1
            ctr_w[(b, a)] += w * (1 - g["radiant_win"])
            ctr_n[(b, a)] += w
            ctr_raw[(b, a)] += 1

    hero_wr = {h: smooth(wins[h], cnt[h]) for h in cnt}
    presence = {h: cnt[h] / (2 * tot_w) for h in cnt}
    synergy = {f"{a}|{b}": smooth(pair_w[(a, b)], pair_n[(a, b)])
               for (a, b) in pair_n if pair_raw[(a, b)] >= MIN_PAIR_GAMES}
    counters = {f"{a}|{b}": [round(smooth(ctr_w[(a, b)], ctr_n[(a, b)], k=10), 4),
                             ctr_raw[(a, b)]]
                for (a, b) in ctr_n if ctr_raw[(a, b)] >= MIN_COUNTER_GAMES}
    return hero_wr, presence, synergy, counters, dict(raw_cnt)


def build_rosters(games, tail_frac=0.25):
    tail = games[int(len(games) * (1 - tail_frac)):]
    freq = defaultdict(lambda: defaultdict(int))
    names = defaultdict(lambda: defaultdict(str))
    for g in tail:
        for side in ("radiant", "dire"):
            team = g[f"{side}_team"]
            if not team_ok(team):
                continue
            for p in g[side]:
                if p["pkey"]:
                    freq[team][p["pkey"]] += 1
                    if p["player"]:
                        names[team][p["pkey"]] = p["player"]
    rosters, rosters_named = {}, {}
    for team, players in freq.items():
        top = sorted(players.items(), key=lambda kv: -kv[1])[:5]
        rosters[team] = [k for k, _ in top] + [""] * (5 - len(top))
        rosters_named[team] = [names[team].get(k, k) for k, _ in top] \
            + [""] * (5 - len(top))
    return rosters, rosters_named




def featurize(g, T, team_feats):
    def side_vals(side):
        hs = [p["hero"] for p in g[side]]
        wr = np.mean([T["hero_wr"].get(h, 0.5) for h in hs])
        pres = np.mean([T["presence"].get(h, 0.0) for h in hs])
        syn = np.mean([T["synergy"].get(f"{a}|{b}", 0.5)
                       for a, b in combinations(sorted(hs), 2)])
        pub = np.mean([T["heroes"][h]["pub_wr"] for h in hs])
        hsk = np.mean([T["heroes"][h]["hs_wr"] for h in hs])
        return wr, pres, syn, pub, hsk

    rwr, rpres, rsyn, rpub, rhs = side_vals("radiant")
    dwr, dpres, dsyn, dpub, dhs = side_vals("dire")

    rad_hs = [p["hero"] for p in g["radiant"]]
    dire_hs = [p["hero"] for p in g["dire"]]

    cs = []
    for a in rad_hs:
        for b in dire_hs:
            v = T["counters"].get(f"{a}|{b}")
            if v is not None:
                cs.append(v[0] - 0.5)
    counter_score = float(np.mean(cs)) if cs else 0.0

    sq = []
    soloq = T["soloq"]
    for a in rad_hs:
        row = soloq.get(a)
        if not row:
            continue
        for b in dire_hs:
            v = row.get(b)
            if v is not None:
                sq.append(v - 0.5)
    soloq_counter_score = float(np.mean(sq)) if sq else 0.0

    vals = {"hero_wr_diff": rwr - dwr, "presence_diff": rpres - dpres,
            "synergy_diff": rsyn - dsyn, "counter_score": counter_score,
            "soloq_counter_score": soloq_counter_score,
            "pub_wr_diff": rpub - dpub, "hs_wr_diff": rhs - dhs}
    vals.update(team_feats)
    return [vals[f] for f in FEATURES]


def make_lgbm():
    return lgb.LGBMClassifier(
        n_estimators=1500, learning_rate=0.03, num_leaves=15,
        max_depth=4, subsample=0.8, colsample_bytree=0.9,
        reg_lambda=1.0, random_state=42, verbose=-1)




def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    print("Loading data...")
    heroes = load_heroes()
    meta, accounts = load_enrichment()
    soloq = load_soloq()
    games = load_matches(heroes, meta, accounts)

   
    
    from teamcanondota import build_team_aliases
    aliases = build_team_aliases(games)
    for g in games:
        g["radiant_team"] = aliases.get(g["radiant_team"], g["radiant_team"])
        g["dire_team"] = aliases.get(g["dire_team"], g["dire_team"])
        g["tier1"] = is_tier1(g["radiant_team"]) or is_tier1(g["dire_team"])

    n_test = int(len(games) * TEST_FRAC)
    train, test = games[:-n_test], games[-n_test:]
    newest_ts = max((g["start_time"] or 0) for g in train) or None
    print(f"  train: {len(train)}, test: {len(test)} "
          f"(chronological split by start_time)")

    hero_wr, presence, synergy, counters, hero_cnt = \
        build_hero_tables(train, newest_ts)
    rosters, rosters_named = build_rosters(games)
    print(f"  {len(synergy)} synergy pairs, {len(counters)} counters, "
          f"{len(rosters)} rosters")

    T = {"hero_wr": hero_wr, "presence": presence, "synergy": synergy,
         "counters": counters, "heroes": heroes, "soloq": soloq}

  
    elo = defaultdict(lambda: ELO_BASE)         
    pelo = defaultdict(lambda: ELO_BASE)         
    last_seen = {}
    tw, tn = defaultdict(float), defaultdict(int)    
    form = defaultdict(lambda: deque(maxlen=FORM_WINDOW))  
    h2h_w, h2h_n = defaultdict(float), defaultdict(int)    
    pw, pn = defaultdict(float), defaultdict(int)     

    
    game_log = []          

    X, y, W, Xt, yt = [], [], [], [], []
    test_tier1 = []
    split_idx = len(train)

    for idx, g in enumerate(games):
        rt, dt = g["radiant_team"], g["dire_team"]

        for t in (rt, dt):
            if team_ok(t) and g["start_time"] and t in last_seen:
                gap = (g["start_time"] - last_seen[t]) / 86400.0
                if gap > ELO_INACTIVITY_DAYS:
                    elo[t] = ELO_BASE + (elo[t] - ELO_BASE) * \
                        ELO_INACTIVITY_SHRINK

        elo_r = elo[rt] if team_ok(rt) else ELO_BASE
        elo_d = elo[dt] if team_ok(dt) else ELO_BASE
        pelo_r = float(np.mean([pelo[p["pkey"]] for p in g["radiant"]]))
        pelo_d = float(np.mean([pelo[p["pkey"]] for p in g["dire"]]))
        twr_r = smooth(tw[rt], tn[rt], k=10) if team_ok(rt) else 0.5
        twr_d = smooth(tw[dt], tn[dt], k=10) if team_ok(dt) else 0.5

        def form_val(t):
            f = form[t]
            return smooth(sum(f), len(f), k=5) if team_ok(t) else 0.5
        form_diff = form_val(rt) - form_val(dt)

        h2h_diff = 0.0
        if team_ok(rt) and team_ok(dt) and h2h_n[(rt, dt)] > 0:
            h2h_diff = smooth(h2h_w[(rt, dt)], h2h_n[(rt, dt)], k=6) - 0.5

        def comfort(side):
            return float(np.mean(
                [smooth(pw[f"{p['pkey']}|{p['hero']}"],
                        pn[f"{p['pkey']}|{p['hero']}"], k=8)
                 for p in g[side]]))

        team_feats = {"elo_diff": (elo_r - elo_d) / ELO_SPREAD,
                      "pelo_diff": (pelo_r - pelo_d) / ELO_SPREAD,
                      "team_wr_diff": twr_r - twr_d,
                      "form_diff": form_diff, "h2h_diff": h2h_diff,
                      "comfort_diff": comfort("radiant") - comfort("dire")}

        row = featurize(g, T, team_feats)
        if idx < split_idx:
            X.append(row)
            y.append(g["radiant_win"])
            W.append(game_weight(g, newest_ts))
        else:
            Xt.append(row)
            yt.append(g["radiant_win"])
            test_tier1.append(g["tier1"])

        game_log.append((g["start_time"], rt, dt, elo_r, elo_d,
                         g["radiant_win"], g["tier1"]))

      
        rwin = g["radiant_win"]
        if team_ok(rt) and team_ok(dt):
            exp_r = 1.0 / (1.0 + 10 ** (-(elo[rt] - elo[dt]) / ELO_SPREAD))
            delta = ELO_K * (rwin - exp_r)
            elo[rt] += delta
            elo[dt] -= delta
            h2h_w[(rt, dt)] += rwin
            h2h_w[(dt, rt)] += 1 - rwin
            h2h_n[(rt, dt)] += 1
            h2h_n[(dt, rt)] += 1
        exp_p = 1.0 / (1.0 + 10 ** (-(pelo_r - pelo_d) / ELO_SPREAD))
        pdelta = PLAYER_ELO_K * (rwin - exp_p)
        for p in g["radiant"]:
            pelo[p["pkey"]] += pdelta
        for p in g["dire"]:
            pelo[p["pkey"]] -= pdelta
        for t in (rt, dt):
            if team_ok(t) and g["start_time"]:
                last_seen[t] = g["start_time"]
        if team_ok(rt):
            tw[rt] += rwin; tn[rt] += 1; form[rt].append(rwin)
        if team_ok(dt):
            tw[dt] += 1 - rwin; tn[dt] += 1; form[dt].append(1 - rwin)
        for side, win in (("radiant", rwin), ("dire", 1 - rwin)):
            for p in g[side]:
                key = f"{p['pkey']}|{p['hero']}"
                pw[key] += win; pn[key] += 1

    X, y, W, Xt, yt = map(np.asarray, (X, y, W, Xt, yt))
    test_tier1 = np.asarray(test_tier1, dtype=bool)

    scaler = StandardScaler().fit(X)
    Xs, Xts = scaler.transform(X), scaler.transform(Xt)
    lr = LogisticRegression(C=1.0, max_iter=2000).fit(Xs, y, sample_weight=W)
    lr_draft = LogisticRegression(C=1.0, max_iter=2000).fit(
        Xs[:, :N_DRAFT], y, sample_weight=W)
    gbm = HistGradientBoostingClassifier(
        max_depth=3, learning_rate=0.05, max_iter=400,
        validation_fraction=0.15, random_state=42).fit(
            X, y, sample_weight=W)

    lgbm = lgbm_draft = None
    if HAS_LGBM:
        cut = int(len(X) * 0.85)
        lgbm = make_lgbm()
        lgbm.fit(X[:cut], y[:cut], sample_weight=W[:cut],
                 eval_set=[(X[cut:], y[cut:])],
                 callbacks=[lgb.early_stopping(100, verbose=False)])
        lgbm_draft = make_lgbm()
        lgbm_draft.fit(X[:cut, :N_DRAFT], y[:cut], sample_weight=W[:cut],
                       eval_set=[(X[cut:, :N_DRAFT], y[cut:])],
                       callbacks=[lgb.early_stopping(100, verbose=False)])

    def scores(p, mask=None):
        yy = yt if mask is None else yt[mask]
        pp = p if mask is None else p[mask]
        return (roc_auc_score(yy, pp), accuracy_score(yy, pp > 0.5),
                log_loss(yy, pp))

    lines = []
    lines.append("=" * 70)
    lines.append("DOTA 2 DRAFT WIN-PROBABILITY - MODEL v2")
    lines.append(f"Train: {len(y)} games   Test (newest): {len(yt)} games")
    lines.append(f"Recency half-life: {RECENCY_HALF_LIFE_DAYS}d | "
                 f"tier-1 weight: x{TIER1_WEIGHT} | "
                 f"tier-1 test games: {int(test_tier1.sum())}")
    lines.append(f"Radiant base winrate in train: {y.mean():.3f}")
    lines.append("=" * 70)
    lines.append("")
    lines.append("MODEL COMPARISON (full model: draft + team features)")
    lines.append("-" * 70)

    model_probs = {}
    if len(yt) > 0:
        model_probs["LogReg"] = lr.predict_proba(Xts)[:, 1]
        model_probs["HistGBM"] = gbm.predict_proba(Xt)[:, 1]
        if lgbm is not None:
            model_probs["LightGBM"] = lgbm.predict_proba(Xt)[:, 1]
        for name, p in model_probs.items():
            auc, acc, ll = scores(p)
            lines.append(f"  {name:<14} AUC={auc:.3f}  acc={acc:.3f}  "
                         f"logloss={ll:.3f}")
        best_name = max(model_probs, key=lambda k: scores(model_probs[k])[0])
        lines.append(f"  -> Best on holdout: {best_name}")
        lines.append("")

        if test_tier1.sum() >= 50:
            lines.append("TIER-1 SUBSET (the games you actually care about)")
            lines.append("-" * 70)
            for name, p in model_probs.items():
                auc, acc, ll = scores(p, test_tier1)
                lines.append(f"  {name:<14} AUC={auc:.3f}  acc={acc:.3f}  "
                             f"logloss={ll:.3f}")
            lines.append("")

        lines.append("BACKTEST: PURELY DRAFT vs DRAFT + TEAM")
        lines.append("-" * 70)
        lines.append(f"  {'model':<10}{'features':<14}{'acc':>8}{'AUC':>8}"
                     f"{'logloss':>10}")
        p_lr_d = lr_draft.predict_proba(Xts[:, :N_DRAFT])[:, 1]
        rows = [("LogReg", "draft only", p_lr_d),
                ("LogReg", "draft+team", model_probs["LogReg"])]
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
            lines.append(f"  -> team information adds {gain_pts:+.1f} "
                         f"accuracy points (LightGBM)")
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
    lines.append("FEATURE IMPORTANCE (perm on holdout; negative = hurts)")
    lines.append("-" * 70)
    lines.append(f"  {'feature':<22}{'perm_imp':>10}{'+/-':>8}"
                 f"{'lgbm_gain%':>12}{'lr_coef':>10}")
    for i in order:
        lines.append(f"  {FEATURES[i]:<22}{perm.importances_mean[i]:>10.4f}"
                     f"{perm.importances_std[i]:>8.4f}"
                     f"{100*gain[i]:>11.1f}%{coefs[i]:>10.3f}")

    lines.append("")
    lines.append("TOP-15 CURRENT ELO (end of dataset)")
    lines.append("-" * 70)
    for t, r in sorted(elo.items(), key=lambda kv: -kv[1])[:15]:
        tag = " [T1]" if is_tier1(t) else ""
        lines.append(f"  {r:7.1f}  {t}{tag}")


    all_ts = [g["start_time"] for g in games if g["start_time"]]
    if all_ts:
        cutoff = max(all_ts) - 120 * 86400
        win_idx = [i for i, g in enumerate(games)
                   if (g["start_time"] or 0) >= cutoff]
        win_label = "last 120 days"
    else:
        win_idx = list(range(int(len(games) * 0.75), len(games)))
        win_label = "newest 25% of games"

    def perf_rating(wins, n, avg_opp):
        p = smooth(wins, n, k=4)
        return avg_opp + ELO_SPREAD * math.log10(p / (1 - p))

    t_stat = defaultdict(lambda: [0, 0.0, 0.0, 0.0])  
    p_stat = defaultdict(lambda: [0, 0.0, 0.0, 0.0, "", ""])
    h_stat = defaultdict(lambda: [0, 0.0])          
    for i in win_idx:
        g = games[i]
        _, rt, dt, elo_r, elo_d, rwin, _ = game_log[i]
        for side, team, win, opp_elo in (("radiant", rt, rwin, elo_d),
                                         ("dire", dt, 1 - rwin, elo_r)):
            if team_ok(team):
                s = t_stat[team]
                s[0] += 1; s[1] += win; s[2] += opp_elo
                s[3] += opp_elo * win
            for p in g[side]:
                s = p_stat[p["pkey"]]
                s[0] += 1; s[1] += win; s[2] += opp_elo
                s[3] += opp_elo * win
                if p["player"]:
                    s[4] = p["player"]
                if team_ok(team):
                    s[5] = team
                hs = h_stat[p["hero"]]
                hs[0] += 1; hs[1] += win

    lines.append("")
    lines.append(f"BEST TEAMS ({win_label}; ranked by performance rating = "
                 f"opp strength + winrate)")
    lines.append("-" * 70)
    lines.append(f"  {'team':<28}{'games':>6}{'wr':>7}{'oppElo':>8}"
                 f"{'beatElo':>9}{'perf':>7}{'elo':>7}")
    rows = []
    for t, (n, w, opp, beat) in t_stat.items():
        if n < 8:
            continue
        avg_opp = opp / n
        avg_beat = beat / w if w else 0.0
        rows.append((perf_rating(w, n, avg_opp), t, n, w / n, avg_opp,
                     avg_beat, elo[t]))
    for perf, t, n, wr, avg_opp, avg_beat, e in sorted(rows)[::-1][:20]:
        tag = " [T1]" if is_tier1(t) else ""
        lines.append(f"  {t[:27]:<28}{n:>6}{wr:>7.1%}{avg_opp:>8.0f}"
                     f"{avg_beat:>9.0f}{perf:>7.0f}{e:>7.0f}{tag}")

    lines.append("")
    lines.append(f"BEST PLAYERS ({win_label}; min 12 games)")
    lines.append("-" * 70)
    lines.append(f"  {'player':<20}{'team':<24}{'games':>6}{'wr':>7}"
                 f"{'beatElo':>9}{'perf':>7}{'pElo':>7}")
    rows = []
    for k, (n, w, opp, beat, name, team) in p_stat.items():
        if n < 12 or not name or name.lower() in GENERIC_NAMES:
            continue
        avg_opp = opp / n
        avg_beat = beat / w if w else 0.0
        rows.append((perf_rating(w, n, avg_opp), name, team, n, w / n,
                     avg_beat, pelo[k]))
    for perf, name, team, n, wr, avg_beat, pe in sorted(rows)[::-1][:25]:
        lines.append(f"  {name[:19]:<20}{team[:23]:<24}{n:>6}{wr:>7.1%}"
                     f"{avg_beat:>9.0f}{perf:>7.0f}{pe:>7.0f}")

    lines.append("")
    lines.append(f"BEST HEROES RIGHT NOW ({win_label}; min 20 pro picks)")
    lines.append("-" * 70)
    lines.append(f"  {'hero':<22}{'picks':>6}{'wr':>7}{'presence':>10}"
                 f"{'pubWr':>8}")
    n_win_games = max(len(win_idx), 1)
    rows = []
    for h, (n, w) in h_stat.items():
        if n < 20:
            continue
        rows.append((smooth(w, n, k=10), h, n, w / n, n / (2 * n_win_games)))
    for swr, h, n, wr, pres in sorted(rows)[::-1][:20]:
        lines.append(f"  {heroes[h]['name'][:21]:<22}{n:>6}{wr:>7.1%}"
                     f"{pres:>10.1%}{heroes[h]['pub_wr']:>8.1%}")

    report_txt = "\n".join(lines)
    print("\n" + report_txt)
    with open(os.path.join(OUT_DIR, "feature_report.txt"), "w",
              encoding="utf-8") as f:
        f.write(report_txt)


    player_raw = {k: [round(smooth(pw[k], pn[k], k=8), 4),
                      round(pw[k] / pn[k], 4) if pn[k] else 0.5, pn[k]]
                  for k in pn}

    def jdump(obj, name):
        with open(os.path.join(OUT_DIR, name), "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)

    jdump({str(h): v for h, v in heroes.items()}, "heroes.json")
    jdump({"hero_wr": {str(k): v for k, v in hero_wr.items()},
           "presence": {str(k): v for k, v in presence.items()},
           
           "counts": {str(k): v for k, v in hero_cnt.items()}},
          "hero_stats.json")
    jdump(synergy, "synergy.json")
    jdump(counters, "counters.json")
    jdump(player_raw, "player_stats.json")
    jdump({t: round(r, 2) for t, r in elo.items() if team_ok(t)},
          "teams.json")
    jdump({t: [tw[t], tn[t]] for t in tn if team_ok(t)}, "team_wr.json")
    jdump({k: round(v, 2) for k, v in pelo.items()}, "player_elo.json")
    jdump({t: [sum(form[t]), len(form[t])] for t in form if team_ok(t)},
          "team_form.json")
    jdump({f"{a}|{b}": [h2h_w[(a, b)], h2h_n[(a, b)]]
           for (a, b) in h2h_n}, "h2h.json")
    jdump(aliases, "team_aliases.json")
    jdump(rosters, "rosters.json")
    jdump(rosters_named, "rosters_named.json")
    jdump({"features": FEATURES, "n_draft": N_DRAFT,
           "coef": lr.coef_[0].tolist(),
           "intercept": float(lr.intercept_[0]),
           "scaler_mean": scaler.mean_.tolist(),
           "scaler_scale": scaler.scale_.tolist(),
           "elo_base": ELO_BASE, "elo_spread": ELO_SPREAD},
          "lr_model.json")
    joblib.dump(gbm, os.path.join(OUT_DIR, "gbm.joblib"))
    if lgbm is not None:
        joblib.dump(lgbm, os.path.join(OUT_DIR, "lgbm.joblib"))
        joblib.dump(lgbm_draft, os.path.join(OUT_DIR, "lgbm_draft.joblib"))
    print(f"\nArtifacts written to {OUT_DIR}/")


if __name__ == "__main__":
    main()