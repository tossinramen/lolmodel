"""Fit every piece of the game simulator from play-by-play, as of a given week.

Nothing here looks past `asof`: every rate is built only from plays before the
week being simulated, so the same code serves the live forecast and the
walk-forward backtest.

Three kinds of thing get fitted:

  situational models  league-wide, from all of 2018 on (recent seasons weighted
                      up): how often teams pass on a down/distance/score/clock,
                      what they do on 4th down, completion odds by air yards
                      and field position. LightGBM, evaluated once onto lookup
                      grids so the engine never calls a model per play.
  team tendencies     recency-weighted and shrunk toward league: pass rate over
                      expected, 4th-down aggressiveness, tempo, sack rates,
                      what each defence allows (completion, yards after catch,
                      interceptions, runs, targets by position).
  player rates        usage (target and carry share among teammates who are
                      active), and efficiency - each player's own air-yards,
                      YAC and rushing samples mixed with his position's pool
                      in proportion to how much evidence he has, plus catch,
                      accuracy, interception and scramble tendencies.

Shrinkage: every team or player rate is (weighted evidence * own rate +
k * prior) / (weighted evidence + k), so a thin sample stays near the prior and
only moves with real evidence. The k values below were set by the backtest.
"""
import math
import pickle

import numpy as np
import pandas as pd

from nflprops import config

# ---------------------------------------------------------------- recency
# (half-life in weeks, multiplier per season back). Usage moves fastest - roles
# change within a season; efficiency is noisier and needs a longer memory.
DECAY = {
    "usage":      (5.0, 0.35),
    "efficiency": (20.0, 0.70),
    "team":       (10.0, 0.50),
}
# Seasons back from the asof season for the league-wide situational models.
STRUCT_SEASON_WEIGHT = 0.85

# ---------------------------------------------------------------- shrinkage (weighted counts)
K = {
    "qb_cpoe": 150, "rec_croe": 60, "def_cpoe": 300, "qb_int": 400, "def_int": 600,
    "off_sack": 250, "def_sack": 250, "qb_scramble": 150, "def_yac": 300,
    "rush_mix": 80, "def_rush": 250, "air_mix": 60, "yac_mix": 40, "rec_yoe": 40,
    "proe": 400, "def_proe": 600, "fourth": 40, "tempo": 120, "def_tgt": 150, "kicker": 40,
}

POS_GROUPS = {"QB": "QB", "RB": "RB", "FB": "RB", "WR": "WR", "TE": "TE"}
POOL_CAP = 4000   # samples kept per empirical pool


def logit(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def week_index(df):
    """A running index over (season, week) so recency counts weeks, not dates -
    the long offseason gap is handled by the per-season multiplier instead."""
    keys = sorted(set(zip(df.season, df.week)))
    return {k: i for i, k in enumerate(keys)}


def recency(df, asof, kind, widx):
    hl, season_mult = DECAY[kind]
    cur = widx.get(asof) if asof in widx else max(widx.values()) + 1
    ago = cur - np.array([widx[(s, w)] for s, w in zip(df.season, df.week)])
    return 0.5 ** (np.maximum(ago, 1) / hl) * season_mult ** (asof[0] - df.season.to_numpy())


def shrink(num, den, prior, k):
    return (num + k * prior) / (den + k)


# ================================================================= preparation
def prepare(pbp):
    df = pbp.copy()
    df["seq"] = np.arange(len(df))
    df["dropback"] = (df.qb_dropback == 1)
    df["is_sack"] = (df.sack == 1)
    df["is_scramble"] = (df.qb_scramble == 1)
    df["scrim"] = df.play_type.isin(["pass", "run"]) & df.down.notna()
    df["pass_att"] = df.scrim & df.dropback & ~df.is_sack & ~df.is_scramble
    df["designed_run"] = df.scrim & (df.play_type == "run") & ~df.is_scramble
    df["game_sec"] = df.game_seconds_remaining
    # The quarterback on a dropback. nflverse files scrambles under the rusher,
    # not the passer, so taking passer_player_id alone loses every scramble.
    df["qb_id"] = df.passer_player_id.where(df.passer_player_id.notna(),
                                            df.rusher_player_id.where(df.is_scramble))
    return df


CENSORED = 1000.0


def cens(yards, td, lo=-15):
    """Yardage samples where a touchdown only says "at least this far": flagged
    by adding CENSORED, so the engine can draw a longer gain when it has more
    field to cover (a 30-yard TD from the 30 is not a 30-yard ceiling)."""
    y = np.asarray(yards, dtype=float).clip(lo, 99)
    return np.where(np.asarray(td) == 1, y + CENSORED, y)


def _sample_pool(values, weights=None, cap=POOL_CAP, seed=0):
    v = np.asarray(values, dtype=float)
    # Plays wiped out by a penalty can carry no yardage; never let a NaN in.
    keep = ~np.isnan(v)
    v = v[keep]
    if weights is not None:
        weights = np.asarray(weights, dtype=float)[keep]
    if len(v) == 0:
        return []
    if weights is None:
        if len(v) <= cap:
            return v.round(1).tolist()
        return np.random.default_rng(seed).choice(v, size=cap, replace=True).round(1).tolist()
    # With weights, resample even small pools so a player's recent games count
    # for more than his old ones - otherwise a 150-carry career pool is flat.
    w = np.asarray(weights, dtype=float)
    size = min(cap, max(len(v) * 3, 60))
    return np.random.default_rng(seed).choice(v, size=size, replace=True, p=w / w.sum()).round(1).tolist()


# ================================================================= situational grids
TOGO = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 12, 15, 20]
YL = list(range(1, 100, 3))                 # 1,4,...,97  (33 buckets)
SCORE = list(range(-24, 25, 3))             # -24..24     (17 buckets)
TIME = list(range(0, 3601, 225))            # game seconds remaining (17 buckets)


def _bucket(grid, x):
    """Index of the nearest grid point - used by the engine for lookups."""
    i = int(np.searchsorted(grid, x))
    if i <= 0:
        return 0
    if i >= len(grid):
        return len(grid) - 1
    return i if grid[i] - x < x - grid[i - 1] else i - 1


def _feat(df):
    gsr = df.game_sec.clip(0, 3600)
    half = np.where(gsr > 1800, gsr - 1800, gsr)
    return pd.DataFrame({
        "down": df.down.astype(float), "togo": df.ydstogo.clip(1, 25).astype(float),
        "yl": df.yardline_100.astype(float), "sd": df.score_differential.clip(-30, 30).astype(float),
        "gsr": gsr.astype(float), "half": half.astype(float),
    })


def _grid_frame(downs):
    rows = []
    for d in downs:
        for t in TOGO:
            for y in YL:
                if t > y and y > 1:           # can't need more than goal distance... keep goal-to-go
                    t_eff = y
                else:
                    t_eff = t
                for s in SCORE:
                    for g in TIME:
                        half = g - 1800 if g > 1800 else g
                        rows.append((d, t_eff, y, s, g, half))
    return pd.DataFrame(rows, columns=["down", "togo", "yl", "sd", "gsr", "half"])


def fit_playcall(df, asof):
    """P(dropback) on downs 1-3, by situation. Shape [3, len(TOGO), len(YL), len(SCORE), len(TIME)]."""
    import lightgbm as lgb
    d = df[df.scrim & df.down.isin([1, 2, 3]) & (df.qb_kneel != 1) & (df.qb_spike != 1)
           & (df.season_type == "REG")]
    w = STRUCT_SEASON_WEIGHT ** (asof[0] - d.season.to_numpy())
    m = lgb.LGBMClassifier(n_estimators=300, learning_rate=0.05, num_leaves=63,
                           min_child_samples=200, verbose=-1)
    m.fit(_feat(d), d.dropback.astype(int), sample_weight=w)
    g = _grid_frame([1, 2, 3])
    p = m.predict_proba(g[["down", "togo", "yl", "sd", "gsr", "half"]])[:, 1]
    return p.reshape(3, len(TOGO), len(YL), len(SCORE), len(TIME)).astype(np.float32)


def fit_fourth(df, asof):
    """P(go), P(field goal), P(punt) on 4th down. Weighted hard toward recent
    seasons: going for it has climbed from 14% (2018) to 21% (2025)."""
    import lightgbm as lgb
    d = df[(df.down == 4) & (df.season_type == "REG") &
           (df.play_type.isin(["pass", "run", "field_goal", "punt"]))]
    y = np.where(d.play_type.isin(["pass", "run"]), 0, np.where(d.play_type == "field_goal", 1, 2))
    w = 0.70 ** (asof[0] - d.season.to_numpy())
    f = _feat(d).drop(columns=["down"])
    m = lgb.LGBMClassifier(objective="multiclass", n_estimators=250, learning_rate=0.05,
                           num_leaves=31, min_child_samples=80, verbose=-1)
    m.fit(f, y, sample_weight=w)
    g = _grid_frame([4]).drop(columns=["down"])
    p = m.predict_proba(g[["togo", "yl", "sd", "gsr", "half"]])
    return p.reshape(len(TOGO), len(YL), len(SCORE), len(TIME), 3).astype(np.float32)


AIR = list(range(-5, 61))


AIR_BANDS = (0, 4, 9, 19)     # YAC band edges: <=0 (screens), 1-4, 5-9, 10-19, 20+


def air_band(air):
    return np.searchsorted(AIR_BANDS, np.asarray(air), side="left")


def dd_bucket(down, togo):
    """Down & distance cell, 0..15: down 1-4 by to-go 1-2 / 3-5 / 6-9 / 10+."""
    tb = np.select([togo <= 2, togo <= 5, togo <= 9], [0, 1, 2], 3)
    return ((np.clip(down, 1, 4) - 1) * 4 + tb).astype(int)


def fit_completion(df, asof):
    """P(complete | air yards, field position, down & distance) - throws into a
    compressed red zone complete less often, and on 3rd and long the defence
    sits on the sticks; on early downs the same throw completes more often."""
    import lightgbm as lgb
    d = df[df.pass_att & df.air_yards.notna() & df.receiver_player_id.notna() & df.down.notna()]
    d = d[d.season >= asof[0] - 4]
    def feats(air, yl, dd):
        # depth past the goal line: end-zone throws are a different catch
        return pd.DataFrame({"air": air, "yl": yl, "dd": dd, "past_goal": np.asarray(air) - np.asarray(yl)})
    f = feats(d.air_yards.clip(-5, 60).to_numpy(), d.yardline_100.to_numpy(),
              dd_bucket(d.down.to_numpy(), d.ydstogo.to_numpy()))
    m = lgb.LGBMClassifier(n_estimators=300, learning_rate=0.05, num_leaves=31,
                           min_child_samples=200, verbose=-1)
    m.fit(f, d.complete_pass.astype(int))
    g = np.array([(a, y, k) for a in AIR for y in range(1, 100) for k in range(16)])
    grid = feats(g[:, 0], g[:, 1], g[:, 2])
    return m.predict_proba(grid)[:, 1].reshape(len(AIR), 99, 16).astype(np.float32)


def fit_int_curve(df, asof):
    """P(interception | attempt) by air yards, smoothed; base for QB/defence offsets."""
    d = df[df.pass_att & df.air_yards.notna() & (df.season >= asof[0] - 4)]
    a = d.air_yards.clip(-5, 60).round().astype(int)
    rate = d.interception.groupby(a).mean().reindex(AIR)
    n = d.interception.groupby(a).size().reindex(AIR).fillna(0)
    base = d.interception.mean()
    rate = ((rate.fillna(base) * n + base * 200) / (n + 200)).rolling(5, center=True, min_periods=1).mean()
    return rate.astype(np.float32).tolist()


def fit_kicking(df, asof):
    d = df[(df.field_goal_attempt == 1) & df.kick_distance.notna() & (df.season >= asof[0] - 4)]
    dist = d.kick_distance.clip(18, 70)
    made = (d.field_goal_result == "made").astype(int)
    # logistic on distance - few kicks past 60 make a smooth form worth having
    from sklearn.linear_model import LogisticRegression
    lr = LogisticRegression().fit(np.c_[dist, dist ** 2], made)
    xs = np.arange(18, 71)
    curve = lr.predict_proba(np.c_[xs, xs ** 2])[:, 1].astype(np.float32).tolist()
    xp = df[(df.extra_point_attempt == 1) & (df.season >= asof[0] - 3)]
    xp_rate = float((xp.extra_point_result == "good").mean())
    two = df[(df.two_point_attempt == 1) & (df.season >= asof[0] - 4)]
    two_rate = float((two.two_point_conv_result == "success").mean())
    return {"fg_curve": curve, "fg_min": 18, "xp": xp_rate, "two": two_rate}


# ================================================================= empirical pools
def _next_start(df, kind):
    """Where the receiving team's next scrimmage play starts after a punt or kickoff."""
    d = df[["game_id", "seq", "posteam", "yardline_100", "scrim", kind, "touchdown",
            "return_touchdown", "season"]].copy()
    scrim = d[d.scrim][["game_id", "seq", "posteam", "yardline_100"]]
    kicks = d[d[kind] == 1]
    nxt = pd.merge_asof(kicks.sort_values("seq"), scrim.sort_values("seq").rename(
        columns={"posteam": "next_team", "yardline_100": "next_yl", "seq": "next_seq"}),
        left_on="seq", right_on="next_seq", by="game_id", direction="forward")
    return nxt


def fit_special(df, asof):
    out = {}
    # Kickoffs: only seasons under the current kickoff rule (2025 on, touchbacks
    # collapsed from ~61% to ~20%) - pooling older seasons would start drives wrong.
    # The first week under the rule has no such kickoffs yet; fall back a season.
    rule = df[(df.season >= 2025) & (df.season <= asof[0])]
    if (rule.kickoff_attempt == 1).sum() < 200:
        rule = df[df.season >= asof[0] - 1]
    ko = _next_start(rule, "kickoff_attempt")
    # On kickoff rows nflverse's posteam is the receiving team (unlike punts).
    ko = ko[ko.next_team == ko.posteam]
    out["kick_start"] = _sample_pool(ko.next_yl.dropna())
    kk = rule[rule.kickoff_attempt == 1]
    out["kick_return_td"] = float(kk.return_touchdown.fillna(0).mean())
    # Punts: resulting field position for the receiving team, by where it was punted from.
    pu = _next_start(df[df.season >= asof[0] - 3], "punt_attempt")
    pu = pu[pu.next_team != pu.posteam].dropna(subset=["next_yl"])
    out["punt_pool"] = {}
    for b in range(0, 100, 5):
        sl = pu[(pu.yardline_100 >= b) & (pu.yardline_100 < b + 5)]
        if len(sl) < 30:
            sl = pu[(pu.yardline_100 >= b - 10) & (pu.yardline_100 < b + 15)]
        out["punt_pool"][b] = _sample_pool(sl.next_yl, cap=1500)
    pp = df[(df.punt_attempt == 1) & (df.season >= asof[0] - 3)]
    out["punt_return_td"] = float(pp.return_touchdown.fillna(0).mean())
    out["punt_block"] = float(pp.punt_blocked.fillna(0).mean())
    return out


def fit_pools(df, asof):
    """League samples the engine draws from."""
    recent = df[df.season >= asof[0] - 3]
    pools = {}
    pa = recent[recent.pass_att & recent.receiver_player_id.notna() & recent.air_yards.notna()]
    comp = pa[pa.complete_pass == 1]
    pools["air_by_pos"], pools["yac_by_pos"], pools["yac_band"] = {}, {}, {}
    of = pa[pa.yardline_100 > 20]
    ofc = comp[(comp.yardline_100 - comp.air_yards) > 20]
    ofc_band = air_band(ofc.air_yards)
    for g in ("RB", "WR", "TE"):
        pools["air_by_pos"][g] = _sample_pool(of[of.receiver_pos == g].air_yards.clip(-10, 70))
        pools["yac_by_pos"][g] = _sample_pool(ofc[ofc.receiver_pos == g].yards_after_catch.fillna(0).clip(-10, 99))
        # YAC depends on where the ball is caught: a screen behind the line comes
        # with blockers out front, a 25-yard dig is usually tackled on the spot.
        pools["yac_band"][g] = []
        for b in range(len(AIR_BANDS) + 1):
            sl = ofc[(ofc.receiver_pos == g) & (ofc_band == b)]
            if len(sl) < 150:
                sl = ofc[ofc_band == b]
            pools["yac_band"][g].append(_sample_pool(cens(sl.yards_after_catch.fillna(0), sl.pass_touchdown, -10)))
    # Red zone: air yards and YAC by distance to goal, since the end zone caps
    # both - open-field samples would hand out touchdowns too freely.
    # Depth is relative to the goal line here, so neighbouring yard lines are
    # pooled on (air - distance to goal) and re-anchored at y.
    # Split by down: early downs take what's there, 3rd/4th attack the end zone.
    pools["rz_air"] = {}
    for y in range(1, 21):
        for late in (False, True):
            span = 1 if not late else 2          # fewer late-down throws: a wider window
            w = pa[(pa.yardline_100 >= y - span) & (pa.yardline_100 <= y + span) & ((pa.down >= 3) == late)]
            pools["rz_air"][(y, late)] = _sample_pool((w.air_yards - w.yardline_100 + y).clip(-10, y + 10), cap=1500)
    rem = (comp.yardline_100 - comp.air_yards)
    # YAC on catches short of the goal line, kept as (YAC - yards left), so 0 is
    # a touchdown and neighbouring distances pool without blurring that line.
    pools["rz_yac"] = {}
    for r in range(1, 21):
        sl = comp[(rem >= max(r - 1, 1)) & (rem <= r + 1)]
        # the touchdown flag decides the 0; recorded YAC on a score can be a yard
        # off the spot, and a non-score always stops at least a yard short
        v = (sl.yards_after_catch.fillna(0) - (sl.yardline_100 - sl.air_yards)).clip(-30, -1)
        v = v.where(sl.pass_touchdown != 1, 0)
        pools["rz_yac"][r] = _sample_pool(v, cap=1500)
    runs = recent[recent.designed_run]
    orun = runs[runs.yardline_100 > 20]
    # Short yardage: sneaks, and everyone else's runs at 1 or 2 to go (stacked boxes)
    sn = runs[runs.sneak]
    pools["sneak"] = _sample_pool(cens(sn.yards_gained, sn.rush_touchdown, -5))
    sy = orun[~orun.sneak]
    pools["short_run"] = {}
    for k in (1, 2):
        for late in (False, True):
            sl = sy[(sy.ydstogo == k) & ((sy.down >= 3) == late)]
            pools["short_run"][(k, late)] = _sample_pool(cens(sl.yards_gained, sl.rush_touchdown))
    pools["run_by_pos"] = {g: _sample_pool(cens(orun[orun.rusher_pos == g].yards_gained,
                                                orun[orun.rusher_pos == g].rush_touchdown))
                           for g in ("RB", "WR", "TE", "QB")}
    # Runs inside the 20 are sampled from runs at that exact distance to goal, so
    # the touchdown rate on a 3rd-and-goal from the 2 matches what really happens.
    pools["rz_run"] = {y: _sample_pool(runs[(runs.yardline_100 == y) & ~runs.sneak].yards_gained.clip(-15, y), cap=1500)
                       for y in range(1, 21)}
    # How deep a throw goes depends on down and distance - on 3rd and long the
    # ball goes past the sticks. Open-field shift by (position, down, distance)
    # relative to that position's overall depth; added to each draw.
    open_field = pa[pa.yardline_100 > 20]
    tb = np.select([open_field.ydstogo <= 2, open_field.ydstogo <= 5, open_field.ydstogo <= 9], [0, 1, 2], 3)
    open_field = open_field.assign(tb=tb)
    pools["air_shift"] = {}
    for g in ("RB", "WR", "TE"):
        sl = open_field[open_field.receiver_pos == g]
        base = sl.air_yards.mean()
        m = sl.groupby(["down", "tb"]).air_yards.agg(["mean", "size"])
        pools["air_shift"][g] = {f"{int(d)}_{int(t)}": float((r["mean"] - base) * r["size"] / (r["size"] + 100))
                                 for (d, t), r in m.iterrows()}
    sc = recent[recent.is_scramble & (recent.yardline_100 > 20)]
    pools["scramble"] = _sample_pool(cens(sc.yards_gained, sc.rush_touchdown, -10))
    sk = recent[recent.is_sack]
    pools["sack"] = _sample_pool(sk.yards_gained.clip(-30, 0))
    ints = recent[recent.interception == 1]
    pools["int_return_td"] = float(ints.return_touchdown.fillna(0).mean())
    # Penalties on scrimmage snaps, offence and defence: (yards, automatic first down)
    snaps = recent[recent.down.notna() & (recent.play_type.isin(["pass", "run", "no_play"]))]
    pen = snaps[snaps.penalty == 1]
    off = pen[pen.penalty_team == pen.posteam]
    de = pen[pen.penalty_team == pen.defteam]
    pools["pen_off_rate"] = len(off) / len(snaps)
    # Clock a penalty event uses up to the next snap (live-ball fouls run a play's worth)
    nx = recent.groupby(["game_id", "qtr"]).game_sec.shift(-1)
    pools["t_pen"] = float((recent.game_sec - nx).loc[pen.index].dropna().clip(0, 60).mean())
    pools["pen_def_rate"] = len(de) / len(snaps)
    pools["pen_off"] = _sample_pool(off.penalty_yards.fillna(10).clip(0, 30), cap=1500)
    dd = de[["penalty_yards", "first_down", "play_type"]].copy()
    dd[["penalty_yards", "first_down"]] = dd[["penalty_yards", "first_down"]].fillna(0)
    # Spot fouls (pass interference) on pass plays: yardage that isn't a flat
    # 5/10/15. Reaching the end zone, those put the ball at the 1, not half the distance.
    dd["spot"] = ((dd.play_type == "pass") & ~dd.penalty_yards.isin([5, 10, 15])).astype(int)
    idx = np.random.default_rng(1).choice(len(dd), size=min(1500, len(dd)), replace=False)
    pools["pen_def"] = [(float(dd.penalty_yards.iloc[i]), int(dd.first_down.iloc[i]), int(dd.spot.iloc[i]))
                        for i in idx]
    # fumbles lost per touch
    rec = recent[recent.pass_att & (recent.complete_pass == 1)]
    pools["fum_rec"] = float(rec.fumble_lost.fillna(0).mean())
    pools["fum_run"] = float(runs.fumble_lost.fillna(0).mean())
    pools["fum_sack"] = float(sk.fumble_lost.fillna(0).mean())
    pools["no_target"] = float(recent[recent.pass_att].receiver_player_id.isna().mean())
    return pools


# ================================================================= clock
def fit_clock(df, asof):
    """Seconds from one snap to the next, by how the play ended and the game
    situation. One sample covers the play itself plus any runoff before the
    next snap, which is exactly what the engine needs to advance the clock."""
    d = df[df.season >= asof[0] - 3].copy()
    d = d[d.down.notna() & d.play_type.isin(["pass", "run"])]
    d["nxt_gsr"] = d.groupby(["game_id", "qtr"]).game_sec.shift(-1)
    d["nxt_team"] = d.groupby(["game_id", "qtr"]).posteam.shift(-1)
    d = d[(d.nxt_team == d.posteam) & d.nxt_gsr.notna() & (d.timeout != 1)]
    d["dt"] = (d.game_sec - d.nxt_gsr).clip(0, 60)
    incomplete = d.pass_att & (d.complete_pass != 1)
    oob = d.out_of_bounds == 1
    late = ((d.qtr == 2) & (d.half_seconds_remaining <= 120)) | ((d.qtr == 4) & (d.game_sec <= 300))
    stops = incomplete | (oob & late)
    d["sit"] = situation_series(d)
    pools = {}
    for sit in ("neutral", "hurry", "milk"):
        for stop in (0, 1):
            sl = d[(d.sit == sit) & (stops == bool(stop))].dt
            pools[f"{sit}_{stop}"] = _sample_pool(sl, cap=2000)
    # Team tempo: median snap-to-snap gap with the clock running in neutral situations.
    neutral_run = d[(d.sit == "neutral") & ~stops]
    w = recency(neutral_run, asof, "team", week_index(df))
    league_med = float(neutral_run.dt.median())
    tempo = {}
    for team, g in neutral_run.assign(w=w).groupby("posteam"):
        num = float((g.dt * g.w).sum())
        den = float(g.w.sum())
        tempo[team] = shrink(num, den, league_med, K["tempo"]) / league_med
    pools["oob_late_rate"] = float(oob[late].mean())
    # Clock a kick uses, from the kick to the next snap (same quarter).
    k = df[df.season >= asof[0] - 3].copy()
    k["nxt"] = k.groupby(["game_id", "qtr"]).game_sec.shift(-1)
    k["dt"] = (k.game_sec - k.nxt).clip(0, 30)
    for name, col in (("t_kick", "kickoff_attempt"), ("t_punt", "punt_attempt"),
                      ("t_fg", "field_goal_attempt")):
        pools[name] = float(k[(k[col] == 1) & k.nxt.notna()].dt.mean())
    return pools, tempo


def situation_series(d):
    sd = d.score_differential
    gsr = d.game_sec
    hurry = ((sd < 0) & (gsr <= 300)) | ((d.qtr == 2) & (d.half_seconds_remaining <= 120))
    milk = (sd > 0) & (gsr <= 360) & (d.qtr >= 4)
    return np.where(hurry, "hurry", np.where(milk, "milk", "neutral"))


# ================================================================= teams
def fit_teams(df, asof, widx, grids):
    """Team tendencies as logit or ratio offsets from league, shrunk."""
    d = df[df.scrim & (df.season_type == "REG") & df.down.isin([1, 2, 3])
           & (df.qb_kneel != 1) & (df.qb_spike != 1)].copy()
    d["w"] = recency(d, asof, "team", widx)
    d["exp_pass"] = expected_pass(d, grids["playcall"])
    teams = {}
    league = {}

    def per(group_col, value, expected=None, prior=None, k=200, frame=None):
        f = d if frame is None else frame
        res = {}
        for t, g in f.groupby(group_col):
            num = float((g[value] * g.w).sum())
            den = float(g.w.sum())
            if expected is not None:
                exp = float((g[expected] * g.w).sum())
                act = shrink(num, den, exp / den if den else 0, k) if den else 0
                res[t] = logit(act) - logit(exp / den if den else 0.5)
            else:
                res[t] = shrink(num, den, prior, k)
        return res

    d["db"] = d.dropback.astype(float)
    proe = per("posteam", "db", "exp_pass", k=K["proe"])
    def_proe = per("defteam", "db", "exp_pass", k=K["def_proe"])

    db = df[df.dropback & df.down.notna()].copy()
    db["w"] = recency(db, asof, "team", widx)
    db["sk"] = db.is_sack.astype(float)
    league["sack"] = float(db.sk.mean())
    # Short of the sticks: real gains pile up a yard shy of the marker and rarely
    # land exactly on it (spots are in inches; ball carriers get stopped at the
    # line to gain). Share of exact-distance gains that should come up short.
    sc = df[df.scrim & (df.season >= asof[0] - 3) & (df.touchdown != 1) & df.yards_gained.notna()]
    edge = (sc.yards_gained - sc.ydstogo).value_counts()
    n0, nm, np_ = (float(edge.get(x, 0)) for x in (0, -1, 1))
    league["short_sticks"] = float(min(max(1 - n0 / max((nm + np_) / 2, 1), 0.0), 0.8))
    # Pressure depends on the situation: 1st & 10 gets the ball out (~5% sacks),
    # 3rd & long holds it for the sticks (~10%). Logit offsets per down & distance
    # cell, from recent seasons, shrunk toward the overall rate.
    rec = db[db.season >= asof[0] - 3]
    cell = dd_bucket(rec.down.to_numpy(), rec.ydstogo.to_numpy())
    base_sk, base_sc = float(rec.sk.mean()), float(rec.is_scramble.mean())
    league["sack_dd"], league["scr_dd"] = [], []
    for k in range(16):
        c = rec[cell == k]
        league["sack_dd"].append(logit(shrink(float(c.sk.sum()), len(c), base_sk, 300)) - logit(base_sk))
        league["scr_dd"].append(logit(shrink(float(c.is_scramble.sum()), len(c), base_sc, 300)) - logit(base_sc))
    # Inside the 20 the field is short and the ball comes out quicker: an extra
    # offset over what down & distance alone predicts there.
    exp_sk = np.array([1 / (1 + np.exp(-(logit(base_sk) + league["sack_dd"][k]))) for k in cell])
    inrz = (rec.yardline_100 <= 20).to_numpy()
    league["sack_rz"] = float(logit(rec.sk.to_numpy()[inrz].mean()) - logit(exp_sk[inrz].mean()))
    # Interceptions the same way, over the air-yards curve: forced throws on
    # 3rd & long, and a compressed field inside the 20.
    ia = df[df.pass_att & df.air_yards.notna() & df.down.notna() & (df.season >= asof[0] - 3)]
    curve = np.asarray(fit_int_curve(df, asof))
    ia_exp = curve[(ia.air_yards.clip(-5, 60).round().astype(int) + 5).to_numpy()]
    ia_int = (ia.interception == 1).to_numpy()
    icell = dd_bucket(ia.down.to_numpy(), ia.ydstogo.to_numpy())
    league["int_dd"] = []
    for k in range(16):
        m = icell == k
        e = float(ia_exp[m].mean()) if m.any() else float(ia_exp.mean())
        league["int_dd"].append(logit(shrink(float(ia_int[m].sum()), float(m.sum()), e, 400)) - logit(e))
    adj = np.array([1 / (1 + np.exp(-(logit(e) + league["int_dd"][k]))) for e, k in zip(ia_exp, icell)])
    irz = (ia.yardline_100 <= 20).to_numpy()
    league["int_rz"] = float(logit(ia_int[irz].mean()) - logit(adj[irz].mean()))
    off_sack = {t: logit(shrink(float((g.sk * g.w).sum()), float(g.w.sum()), league["sack"], K["off_sack"]))
                - logit(league["sack"]) for t, g in db.groupby("posteam")}
    def_sack = {t: logit(shrink(float((g.sk * g.w).sum()), float(g.w.sum()), league["sack"], K["def_sack"]))
                - logit(league["sack"]) for t, g in db.groupby("defteam")}

    pa = df[df.pass_att & df.air_yards.notna() & df.receiver_player_id.notna()].copy()
    pa["w"] = recency(pa, asof, "team", widx)
    pa["xc"] = expected_completion(pa, grids["completion"])
    def_cpoe = {}
    for t, g in pa.groupby("defteam"):
        act = float((g.complete_pass * g.w).sum()) / max(float(g.w.sum()), 1e-9)
        exp = float((g.xc * g.w).sum()) / max(float(g.w.sum()), 1e-9)
        a = shrink(act * g.w.sum(), g.w.sum(), exp, K["def_cpoe"])
        def_cpoe[t] = logit(a) - logit(exp)
    pai = df[df.pass_att & (df.season >= asof[0] - 2)].copy()
    pai["w"] = recency(pai, asof, "team", widx)
    league["int"] = float(pai.interception.mean())
    def_int = {t: logit(shrink(float((g.interception * g.w).sum()), float(g.w.sum()), league["int"], K["def_int"]))
               - logit(league["int"]) for t, g in pai.groupby("defteam")}
    comp = pa[pa.complete_pass == 1]
    league["yac"] = float(comp.yards_after_catch.fillna(0).mean())
    def_yac = {t: shrink(float((g.yards_after_catch.fillna(0) * g.w).sum()), float(g.w.sum()),
                         league["yac"], K["def_yac"]) / league["yac"] for t, g in comp.groupby("defteam")}
    runs = df[df.designed_run].copy()
    runs["w"] = recency(runs, asof, "team", widx)
    league["ypc"] = float(runs.yards_gained.mean())
    def_rush = {t: shrink(float((g.yards_gained * g.w).sum()), float(g.w.sum()), league["ypc"], K["def_rush"])
                - league["ypc"] for t, g in runs.groupby("defteam")}
    # Target mix allowed by position: some defences funnel targets to tight ends.
    tg = pa[pa.receiver_pos.isin(["RB", "WR", "TE"])]
    league_mix = tg.receiver_pos.value_counts(normalize=True).to_dict()
    def_tgt = {}
    for t, g in tg.groupby("defteam"):
        tot = float(g.w.sum())
        def_tgt[t] = {p: shrink(float(g.w[g.receiver_pos == p].sum()), tot, league_mix.get(p, 0.33), K["def_tgt"])
                      / league_mix.get(p, 0.33) for p in ("RB", "WR", "TE")}

    # 4th-down aggressiveness vs the situational model, mostly the coach's call.
    f4 = df[(df.down == 4) & (df.season_type == "REG") &
            df.play_type.isin(["pass", "run", "field_goal", "punt"])].copy()
    f4["w"] = recency(f4, asof, "team", widx)
    f4["go"] = f4.play_type.isin(["pass", "run"]).astype(float)
    f4["exp_go"] = expected_fourth(f4, grids["fourth"])[:, 0]
    # The league keeps getting more aggressive faster than a pooled grid can
    # follow: an era offset from recent (recency-weighted) decisions, and team
    # tendencies measured on top of it.
    era = logit(float((f4.go * f4.w).sum() / f4.w.sum())) - logit(float((f4.exp_go * f4.w).sum() / f4.w.sum()))
    league["fourth_era"] = float(era)
    fourth = {}
    for t, g in f4.groupby("posteam"):
        num = float((g.go * g.w).sum())
        den = float(g.w.sum())
        eg = g.exp_go.clip(1e-4, 1 - 1e-4)
        exp_era = float((1 / (1 + np.exp(-(np.log(eg / (1 - eg)) + era))) * g.w).sum())
        prior = exp_era / den if den else 0.2
        act = shrink(num, den, prior, K["fourth"])
        fourth[t] = logit(act) - logit(prior) + era

    # Sneak rate on 3rd/4th & 1 runs by team, and how much less often the same
    # call comes on early downs or at 2 to go (league ratios).
    sr = df[df.designed_run & (df.ydstogo <= 2) & (df.season >= asof[0] - 2)].copy()
    key = sr[(sr.ydstogo == 1) & sr.down.isin([3, 4])]
    base = float(key.sneak.mean())
    league["sneak"] = base
    # Pass share of 4th-down tries by yards to go (index 1..10, 10 = 10+)
    f4 = df[df.scrim & (df.down == 4) & (df.season >= asof[0] - 3) & (df.qb_kneel != 1)]
    tg = f4.ydstogo.clip(1, 10).astype(int)
    lg = float(f4.dropback.mean())
    league["fourth_pass"] = [lg] + [shrink(float(f4.dropback[tg == t].sum()), float((tg == t).sum()), lg, 20)
                                   for t in range(1, 11)]
    league["sneak_adj"] = {
        "early1": logit(float(sr[(sr.ydstogo == 1) & sr.down.isin([1, 2])].sneak.mean())) - logit(base),
        "two": logit(float(sr[sr.ydstogo == 2].sneak.mean())) - logit(base)}
    # A scheme call: last season and this one, counted plainly (~40 a season per team)
    key = key[key.season >= asof[0] - 1]
    sneak = {t: shrink(float(g.sneak.sum()), float(len(g)), base, 15) for t, g in key.groupby("posteam")}

    for t in set(proe) | set(def_proe):
        teams[t] = {"sneak": sneak.get(t, base),"proe": proe.get(t, 0.0), "def_proe": def_proe.get(t, 0.0),
                    "off_sack": off_sack.get(t, 0.0), "def_sack": def_sack.get(t, 0.0),
                    "def_cpoe": def_cpoe.get(t, 0.0), "def_int": def_int.get(t, 0.0),
                    "def_yac": def_yac.get(t, 1.0), "def_rush": def_rush.get(t, 0.0),
                    "def_tgt": def_tgt.get(t, {"RB": 1, "WR": 1, "TE": 1}),
                    "fourth": fourth.get(t, 0.0)}
    return teams, league


def expected_pass(d, grid):
    out = np.empty(len(d), dtype=float)
    for i, (dn, t, y, s, g) in enumerate(zip(d.down, d.ydstogo, d.yardline_100,
                                             d.score_differential, d.game_sec)):
        out[i] = grid[int(dn) - 1, _bucket(TOGO, min(t, 20)), _bucket(YL, y),
                      _bucket(SCORE, max(-24, min(24, s))), _bucket(TIME, g)]
    return out


def expected_fourth(d, grid):
    out = np.empty((len(d), 3), dtype=float)
    for i, (t, y, s, g) in enumerate(zip(d.ydstogo, d.yardline_100, d.score_differential, d.game_sec)):
        out[i] = grid[_bucket(TOGO, min(t, 20)), _bucket(YL, y),
                      _bucket(SCORE, max(-24, min(24, s))), _bucket(TIME, g)]
    return out


def expected_completion(d, grid):
    a = (d.air_yards.clip(-5, 60).round().astype(int) + 5).to_numpy()
    y = (d.yardline_100.clip(1, 99).astype(int) - 1).to_numpy()
    k = dd_bucket(d.down.fillna(1).to_numpy(), d.ydstogo.fillna(10).to_numpy())
    return grid[a, y, k]


# ================================================================= players
def fit_players(df, asof, widx, grids, league, activity):
    """Per-player efficiency, plus the history needed to work out usage shares."""
    players = {}
    pa = df[df.pass_att & df.air_yards.notna()].copy()
    pa["w"] = recency(pa, asof, "efficiency", widx)
    pa["xc"] = expected_completion(pa, grids["completion"])
    tgt = pa[pa.receiver_player_id.notna()].copy()
    # expected YAC by (position, air band), from open-field catches
    tgt["rpos"] = tgt.receiver_pos.fillna("WR")
    tgt["band"] = air_band(tgt.air_yards)
    oc = tgt[(tgt.complete_pass == 1) & ((tgt.yardline_100 - tgt.air_yards) > 20)]
    xy = oc.groupby(["rpos", "band"]).yards_after_catch.apply(lambda s: s.fillna(0).clip(-10, 60).mean())
    tgt["xyac"] = [xy.get((p, b), 4.0) for p, b in zip(tgt.rpos, tgt.band)]

    # receivers: catch rate over expected, air yards and YAC samples
    for pid, g in tgt.groupby("receiver_player_id"):
        w = g.w.to_numpy()
        act = float((g.complete_pass * w).sum())
        exp = float((g.xc * w).sum())
        den = float(w.sum())
        rate = shrink(act, den, exp / den if den else 0.6, K["rec_croe"])
        c = g[(g.complete_pass == 1) & ((g.yardline_100 - g.air_yards) > 20)]
        g = g[g.yardline_100 > 20]
        # YAC over what a catch at that depth by that position usually gets
        yoe_num = float(((c.yards_after_catch.fillna(0).clip(-10, 60) - c.xyac) * c.w).sum())
        yoe_den = float(c.w.sum())
        players.setdefault(pid, {})
        players[pid].update({
            "croe": logit(rate) - logit(exp / den if den else 0.6),
            "air": _sample_pool(g.air_yards.clip(-10, 70), g.w, cap=400),
            "air_n": den,
            "yac": _sample_pool(c.yards_after_catch.fillna(0).clip(-10, 99), c.w, cap=300) if len(c) else [],
            "yac_n": float(c.w.sum()),
            "yoe": yoe_num / (yoe_den + K["rec_yoe"]),
        })
    # passers: accuracy over expected, interceptions, scrambles. Accuracy is
    # measured on targeted throws only - the completion grid describes those,
    # and the engine handles throwaways separately. Counting throwaways here
    # made every QB look ~0.075 logit worse than he is.
    for pid, g in pa[pa.passer_player_id.notna()].groupby("passer_player_id"):
        t = g[g.receiver_player_id.notna()]
        tw = t.w.to_numpy()
        act = float((t.complete_pass * tw).sum())
        exp = float((t.xc * tw).sum())
        tden = float(tw.sum())
        rate = shrink(act, tden, exp / tden if tden else 0.66, K["qb_cpoe"])
        w = g.w.to_numpy()
        den = float(w.sum())
        ints = shrink(float((g.interception * w).sum()), den, league["int"], K["qb_int"])
        players.setdefault(pid, {})
        players[pid].update({"cpoe": logit(rate) - logit(exp / tden if tden else 0.66),
                             "int_off": logit(ints) - logit(league["int"])})
    db = df[df.dropback & df.qb_id.notna()].copy()
    db["w"] = recency(db, asof, "efficiency", widx)
    league_scr = float(db.is_scramble.mean())
    for pid, g in db.groupby("qb_id"):
        sc = g[g.is_scramble & (g.yardline_100 > 20)]
        players.setdefault(pid, {})
        players[pid]["scramble"] = shrink(float((g.is_scramble * g.w).sum()), float(g.w.sum()),
                                          league_scr, K["qb_scramble"])
        players[pid]["scr_yds"] = _sample_pool(cens(sc.yards_gained, sc.rush_touchdown, -10), sc.w, cap=200) if len(sc) else []
        players[pid]["scr_n"] = float(sc.w.sum())
    # rushers: own carry samples, mixed with the position pool by evidence
    runs = df[df.designed_run & df.rusher_player_id.notna() & (df.yardline_100 > 20)].copy()
    runs["w"] = recency(runs, asof, "efficiency", widx)
    for pid, g in runs.groupby("rusher_player_id"):
        players.setdefault(pid, {})
        players[pid]["rush"] = _sample_pool(cens(g.yards_gained, g.rush_touchdown), g.w, cap=400)
        players[pid]["rush_n"] = float(g.w.sum())
    return players


def fit_usage(activity, df, asof, widx):
    """Target and carry shares, each measured only over games the player was active.

    Dividing by every team game would make a player who missed a month look
    like a bit part; dividing by the games he played says how much of the
    offence runs through him when he is out there.
    """
    pa = df[df.pass_att & df.receiver_player_id.notna()][["game_id", "posteam", "receiver_player_id", "season", "week"]]
    runs = df[df.designed_run & ~df.sneak & df.rusher_player_id.notna()][["game_id", "posteam", "rusher_player_id", "season", "week"]]
    team_tgt = pa.groupby(["game_id", "posteam"]).size()
    team_car = runs.groupby(["game_id", "posteam"]).size()
    tg = pa.groupby(["game_id", "posteam", "receiver_player_id"]).size()
    cr = runs.groupby(["game_id", "posteam", "rusher_player_id"]).size()
    # only games before the week being predicted (the snap table runs to today)
    act = activity[(activity.season < asof[0]) | ((activity.season == asof[0]) & (activity.week < asof[1]))].copy()
    act["w"] = recency(act, asof, "usage", widx)
    usage = {}
    for (pid, team), g in act.groupby(["player_id", "team"]):
        keys_t = [(gid, team, pid) for gid in g.game_id]
        t_num = np.array([tg.get(k, 0) for k in keys_t], dtype=float)
        t_den = np.array([team_tgt.get((gid, team), 0) for gid in g.game_id], dtype=float)
        c_num = np.array([cr.get(k, 0) for k in keys_t], dtype=float)
        c_den = np.array([team_car.get((gid, team), 0) for gid in g.game_id], dtype=float)
        w = g.w.to_numpy()
        usage[(pid, team)] = {
            "tgt": float((t_num * w).sum() / max((t_den * w).sum(), 1e-9)),
            "car": float((c_num * w).sum() / max((c_den * w).sum(), 1e-9)),
            "w": float(w.sum()), "last": (int(g.season.max()), int(g[g.season == g.season.max()].week.max())),
            "games": int(len(g)),
        }
    # Shares measured over a player's own games add up to well over 100%: a
    # backup's comes mostly from games the starter missed. Re-estimate each
    # player's pull as a multinomial share relative to whoever else was on the
    # field each game (fit per team by the MM algorithm), then scale so a full
    # recent lineup sums to one. The engine renormalises over who is active, so
    # these numbers are exactly what it needs.
    for team, ta in act[act.season >= asof[0] - 1].groupby("team"):
        for key, counts, totals in (("tgt", tg, team_tgt), ("car", cr, team_car)):
            theta = _share_model(ta, team, counts, totals)
            for pid, th in theta.items():
                u = usage.get((pid, team))
                if u is not None:
                    u[key + "_raw"] = u[key]
                    u[key] = th
    return usage


SHARE_PRIOR = (0.03, 8.0)     # (share, weighted team-opportunities) a thin sample is pulled toward


def _share_model(ta, team, counts, totals, iters=80):
    """Per-snap pull theta (MM fit of a multinomial share model with each
    player's snap fraction as exposure), times his usual playing time."""
    games = ta.game_id.unique()
    w_g = ta.groupby("game_id").w.max().to_dict()
    x = {(r.game_id, r.player_id): max(float(r.offense_pct), 0.01) for r in ta.itertuples()}
    active = ta.groupby("game_id").player_id.apply(list).to_dict()
    N = {g: float(totals.get((g, team), 0)) for g in games}
    players = sorted(set(ta.player_id))
    num = {p: 0.0 for p in players}
    for g in games:
        for p in active[g]:
            num[p] += w_g[g] * counts.get((g, team, p), 0)
    a0, b0 = SHARE_PRIOR[0] * SHARE_PRIOR[1], SHARE_PRIOR[1]
    theta = {p: 1.0 / max(len(players), 1) for p in players}
    for _ in range(iters):
        den = {p: 0.0 for p in players}
        for g in games:
            if N[g] <= 0:
                continue
            S = sum(theta[q] * x[(g, q)] for q in active[g])
            f = w_g[g] * N[g] / max(S, 1e-12)
            for q in active[g]:
                den[q] += f * x[(g, q)]
        theta = {p: (num[p] + a0) / (den[p] + b0) for p in players}
    # usual playing time: median snap share over his last six games, leaving
    # out early exits (under a third of his own median - usually an injury).
    # A median, so one game covering for an injured starter doesn't set it.
    play = {}
    for p, gp in ta.sort_values(["season", "week"]).groupby("player_id"):
        sh = gp.offense_pct.to_numpy()[-6:]
        keep = sh >= np.median(sh) / 3
        play[p] = float(np.median(sh[keep])) if keep.any() else float(np.median(sh))
    pull = {p: theta[p] * play[p] for p in players}
    # scale: the most recent game's lineup sums to one
    order = ta.drop_duplicates("game_id").sort_values(["season", "week"]).game_id.tolist()
    S = sum(pull[q] for q in active[order[-1]]) or 1.0
    return {p: pull[p] / S for p in players}


def fit_kickers(df, asof, widx, kick):
    fg = df[(df.field_goal_attempt == 1) & df.kick_distance.notna()].copy()
    fg["w"] = recency(fg, asof, "efficiency", widx)
    curve = kick["fg_curve"]
    fg["xm"] = [curve[int(min(max(d, 18), 70)) - 18] for d in fg.kick_distance]
    fg["made"] = (fg.field_goal_result == "made").astype(float)
    out = {}
    # kicker identity isn't a column; the posteam's kicker in a season is close enough
    for team, g in fg[fg.season >= asof[0] - 1].groupby("posteam"):
        act = float((g.made * g.w).sum())
        exp = float((g.xm * g.w).sum())
        den = float(g.w.sum())
        rate = shrink(act, den, exp / den, K["kicker"])
        out[team] = logit(rate) - logit(exp / den)
    return out


# ================================================================= everything
def fit_all(pbp, activity, posmap, asof):
    """All parameters for simulating games in week `asof` = (season, week)."""
    df = prepare(pbp)
    df["receiver_pos"] = df.receiver_player_id.map(posmap)
    df["rusher_pos"] = df.rusher_player_id.map(posmap)
    # QB sneaks (incl. the tush push) are their own short-yardage play, called
    # by team, and kept out of the QB's ordinary carry share.
    df["sneak"] = df.designed_run & (df.rusher_pos == "QB") & (df.ydstogo <= 2)
    widx = week_index(pd.concat([df[["season", "week"]], pd.DataFrame({"season": [asof[0]], "week": [asof[1]]})]))
    grids = {"playcall": fit_playcall(df, asof), "fourth": fit_fourth(df, asof),
             "completion": fit_completion(df, asof)}
    teams, league = fit_teams(df, asof, widx, grids)
    clock, tempo = fit_clock(df, asof)
    for t, v in tempo.items():
        teams.setdefault(t, {})["tempo"] = v
    kick = fit_kicking(df, asof)
    params = {
        "asof": asof, "grids": grids, "int_curve": fit_int_curve(df, asof), "kick": kick,
        "special": fit_special(df, asof), "pools": fit_pools(df, asof), "clock": clock,
        "teams": teams, "league": league,
        "players": fit_players(df, asof, widx, grids, league, activity),
        "usage": fit_usage(activity, df, asof, widx),
        "kickers": fit_kickers(df, asof, widx, kick),
        "axes": {"TOGO": TOGO, "YL": YL, "SCORE": SCORE, "TIME": TIME, "AIR": AIR},
    }
    return params


def save(params, path):
    with open(path, "wb") as fh:
        pickle.dump(params, fh, protocol=pickle.HIGHEST_PROTOCOL)


def load(path):
    with open(path, "rb") as fh:
        return pickle.load(fh)
