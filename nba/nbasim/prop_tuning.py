"""Test prop probability calibration and pregame features on timestamped boards.

Run offline from nba/ with cached player logs, shot charts and sim snapshots:
    python -m nbasim.prop_tuning
"""
from collections import Counter
import json

import numpy as np
import pandas as pd
from scipy.special import expit, logit

from nbaprops import espn_shots
from . import data, top20, toppicks_replay as replay

KEY = ["date", "gid", "pid", "stat", "line"]
BOX = ["PTS", "REB", "AST"]
PARTS = dict(zip(replay.STATS, [(0,), (1,), (2,), (0, 1), (0, 2), (0, 1, 2), (1, 2)]))
FEATURES = {"role L5": ["min_change", "rate_change"], "opponent": ["opp"], "H2H": ["h2h"],
            "shot mix": ["shot"], "all inputs": ["min_change", "rate_change", "opp", "h2h", "shot"]}


def log_history():
    """Previous per-minute rates attached to each player game for schedule adjustment."""
    cols = ["MIN", *BOX, "FGA", "FTA", "TOV"]
    p = pd.concat([pd.read_parquet(data.CACHE / f"P_logs_{s}.parquet",
                                   columns=["GAME_DATE", "PLAYER_ID", "OPP", *cols])
                   for s in data.SEASONS[-3:]], ignore_index=True)
    p = p.loc[p.MIN > 0].sort_values("GAME_DATE").reset_index(drop=True)
    prior = p.groupby("PLAYER_ID")[["MIN", *BOX]].transform(lambda x: x.shift().rolling(20, min_periods=6).mean())
    p[["e" + c for c in BOX]] = prior[BOX].div(prior.MIN, axis=0).mul(p.MIN, axis=0)
    p["role"] = np.digitize(prior.MIN, [18, 28])
    return p


def shot_bucket(x, y, three, kind):
    """Pool ESPN descriptions into shot groups with a useful sample size."""
    zone = espn_shots.zone(x, y, three)
    difficult = any(word in kind.lower() for word in ("pullup", "step back", "fade away", "floating"))
    return f"{zone}_{'moving' if difficult else 'other'}"


def shot_history():
    """Read dated shooter profiles plus opponent makes/attempts from the local ESPN cache."""
    if not espn_shots.OUT.exists():
        return pd.DataFrame(), pd.DataFrame(), 0
    raw = json.loads(espn_shots.OUT.read_text(encoding="utf-8"))
    profiles = Counter()
    for pid, shots in raw["players"].items():
        for date, _, x, y, _, three, kind in shots:
            profiles[date, pid, shot_bucket(x, y, three, raw["types"][kind])] += 1
    results, games = Counter(), 0
    for path in espn_shots.CACHE.glob("*.json"):
        game = json.loads(path.read_text(encoding="utf-8"))
        teams = set(game["teams"].values())
        if len(teams) != 2 or not game.get("shots"):
            continue
        games += 1
        for _, offense, x, y, made, three, kind in game["shots"]:
            if offense in teams:
                opponent, = teams - {offense}
                results[game["date"], opponent, shot_bucket(x, y, three, kind), made] += 1
    shooters = pd.DataFrame([(*k, n) for k, n in profiles.items()], columns=["date", "pid", "bucket", "n"])
    defense = pd.DataFrame([(*k, n) for k, n in results.items()], columns=["date", "opp", "bucket", "made", "n"])
    return shooters, defense, games


def shot_matchups(date, players, defense):
    if players.empty or defense.empty:
        return {}
    profiles = players[(players.date < date) & (players.date >= day_ago(date, 60))]
    games = defense[(defense.date < date) & (defense.date >= day_ago(date, 60))].copy()
    games["makes"] = games.made * games.n
    league = games.groupby("bucket")[["n", "makes"]].sum()
    league_pct = league.makes / league.n
    teams = games.groupby(["opp", "bucket"])[["n", "makes"]].sum()
    teams["base"] = teams.index.get_level_values("bucket").map(league_pct)
    # Shrink the opponent's make percentage and the player's average shot mix.
    shift = (teams.makes - teams.n * teams.base) / (teams.n + 100)
    profile = profiles.groupby(["pid", "bucket"]).n.sum().unstack(fill_value=0)
    days_shots = profile.sum(axis=1)
    share = profile.div(days_shots + 40, axis=0)
    multipliers = [3 if "3_" in bucket else 2 for bucket in profile.columns]
    defense_by_bucket = shift.unstack(fill_value=0).reindex(columns=profile.columns, fill_value=0).fillna(0)
    return share.mul(multipliers, axis=1).dot(defense_by_bucket.T).mul(15).stack().to_dict()


def day_ago(date, days):
    return (pd.Timestamp(date) - pd.Timedelta(days=days)).date().isoformat()


def add_features(rows, p, shooters, shot_defense):
    """Make features using only events on strictly earlier calendar dates."""
    rows = rows.copy()
    box_cols = [*BOX, *["e" + c for c in BOX]]
    pids = p.PLAYER_ID.astype(str)
    p = p.assign(pid=pids, date=p.GAME_DATE.astype(str))
    p["shots_used"] = p.FGA + .44 * p.FTA + p.TOV
    feature_rows = []
    for date, daily in rows.groupby("date", sort=True):
        past = p[p.date < date]
        # Split the five recent games from the preceding 20 so the comparison has no overlap.
        form = past[past.pid.isin(set(daily.pid))].groupby("pid").tail(25).copy()
        form["recent"] = form.groupby("pid").cumcount(ascending=False) < 5
        form = form.groupby(["pid", "recent"])[["MIN", "shots_used", "REB", "AST"]].agg(["sum", "size"])
        team_games = past[past.date >= day_ago(date, 180)].dropna(subset=box_cols)
        weights = np.exp2(-(pd.Timestamp(date) - pd.to_datetime(team_games.date)).dt.days / 45)
        team_totals = team_games[box_cols].mul(weights, axis=0).groupby([team_games.OPP, team_games.role]).sum()
        league_totals = team_totals.groupby(level="role").sum()
        h2h_games = past[(past.date >= day_ago(date, 400)) & past.pid.isin(set(daily.pid))].dropna(subset=box_cols)
        h2h = h2h_games.groupby(["pid", "OPP"])[box_cols].sum()
        shot = shot_matchups(date, shooters, shot_defense)
        for r in daily.itertuples():
            parts = list(PARTS[r.stat])
            _, away, home = r.gid.split("_")
            opp = away if r.team == home else home
            min_change, rate_change, role = 0.0, 0.0, 1
            if (r.pid, True) in form.index and (r.pid, False) in form.index:
                last, earlier = form.loc[(r.pid, True)], form.loc[(r.pid, False)]
                n = earlier["MIN", "size"]
                m = last["MIN", "sum"] / 5
                role = int(np.digitize((last["MIN", "sum"] + earlier["MIN", "sum"]) / (5 + n), [18, 28]))
                min_change = np.clip((m - earlier["MIN", "sum"] / n) / 6, -2, 2) * (n / (n + 5))
                inputs = ["shots_used", "REB", "AST"]
                for k in parts:
                    base = (earlier[inputs[k], "sum"] + 1) / earlier["MIN", "sum"]
                    recent = (last[inputs[k], "sum"] + 60 * base) / (last["MIN", "sum"] + 60)
                    rate_change += np.clip(np.log(recent / base), -0.5, 0.5) * (5 / len(parts))

            def residual(totals, key, prior_counts):
                if key not in totals.index:
                    return 1.0
                vals = totals.loc[key].to_numpy()
                return (vals[parts].sum() + prior_counts) / (vals[np.array(parts) + 3].sum() + prior_counts)

            matchup = residual(team_totals, (opp, role), 200) / residual(league_totals, role, 0.01)
            h = residual(h2h, (r.pid, opp), 75)
            feature_rows.append((r.Index, min_change, rate_change, 5 * np.log(matchup), 5 * np.log(h),
                                 shot.get((r.pid, opp), 0.0) if 0 in parts else 0.0))
    features = pd.DataFrame(feature_rows, columns=["index", "min_change", "rate_change", "opp", "h2h", "shot"])
    return rows.join(features.set_index("index"))


def settled_snapshots(teams):
    for date, (_, games, board) in sorted(replay.snapshots().items()):
        slate = [g for g in board["games"] if g["date"] == date]
        if slate and all(g["away"] in teams[date] and g["home"] in teams[date] for g in slate):
            yield date, games, board


def main_quotes(date, games, board, box):
    props = [p for p in board["props"] if p["main"]]
    offers = replay.candidates(date, games, {"props": props}, box)
    if not offers:
        return pd.DataFrame()
    x = pd.DataFrame(offers, columns=[*KEY, "book", "over", "under", "paired", "main", "sim", "market", "actual"])
    x = x[x.paired].groupby(KEY, as_index=False).agg(over=("over", "max"), under=("under", "max"),
                                                   sim=("sim", "first"), market=("market", "first"), actual=("actual", "first"))
    x["team"] = x.pid.map({pid: p["t"] for pid, p in board["players"].items()})
    return x.assign(won=x.actual.gt(x.line))


def sample():
    box, teams = replay.box_scores()
    frames, cards = [], {}
    for date, games, board in settled_snapshots(teams):
        x = main_quotes(date, games, board, box)
        if x.empty:
            continue
        frames.append(x)
        cards[date] = {}
        for name, cutoff in (("v3 with H2H filter", top20.H2H_RED), ("v3 without H2H filter", None)):
            ranked = top20.picks_for(games, board["props"], date, board, h2h_cutoff=cutoff)
            cards[date][name] = replay.fixed_picks([p for p in ranked if p["ev"] > 0], date, box, 10)
    rows = pd.concat(frames, ignore_index=True)
    return rows.assign(paired=True, main=True).dropna(subset=["team"]), cards


def calibration_design(rows):
    raw = logit(rows.sim.clip(.01, .99).to_numpy())
    by_stat = np.column_stack([rows.stat.eq(stat) for stat in replay.STATS])
    return np.column_stack([np.ones(len(rows)), raw, by_stat, raw[:, None] * by_stat])


def predictions(rows):
    rows = rows.copy()
    market, base = replay.design(rows)
    raw_design = calibration_design(rows)
    base_ridge = np.r_[40, 40, 40, np.repeat(200, len(replay.STATS) * 2)]
    variants = {"calibrated raw": (np.zeros(len(rows)), raw_design, base_ridge[1:]),
                "market + sim": (market, base, base_ridge)}
    for name, features in FEATURES.items():
        x = np.column_stack([base, rows[features].to_numpy(float)])
        variants[name] = (market, x, np.r_[base_ridge, np.repeat(60, len(features))])
    actual = rows.actual.notna().to_numpy()
    y = rows.won.to_numpy(float)
    dates = rows.date.unique()
    for name, (offset, x, ridge) in variants.items():
        p = np.full(len(rows), np.nan)
        for date in dates[replay.WARMUP:]:
            train = rows.date.lt(date).to_numpy() & actual
            test = rows.date.eq(date).to_numpy()
            beta = replay.fit(offset[train], x[train], y[train], np.ones(train.sum()), ridge)
            p[test] = expit(offset[test] + x[test] @ beta)
        rows[name] = p
    return rows, ["sim", "market", *variants]


def report(rows, models):
    p_side = rows.sim.where(rows.sim >= .5, 1 - rows.sim)
    wins = rows.won.eq(rows.sim.ge(.5))
    band = rows[rows.actual.notna() & p_side.between(.70, .75, inclusive="left")]
    print("Raw 70–75% calls, one row per line, DNPs removed")
    for name, x in [("all", band), *band.groupby("stat")]:
        print(f"  {name:4s} n={len(x):4d}  said {p_side[x.index].mean():.1%}  hit {wins[x.index].mean():.1%}")
    scored = rows[rows["market + sim"].notna()].copy()
    truth = scored[scored.actual.notna()]
    later_band = truth.loc[truth.index.intersection(band.index)]
    print(f"Holdout 70–75% subset ({len(later_band)} lines)")
    for label in ("sim", "calibrated raw", "market"):
        prob = later_band[label].where(later_band.sim >= .5, 1 - later_band[label])
        print(f"  {label:16s} {prob.mean():.1%} forecast vs {wins[later_band.index].mean():.1%} actual")
    print(f"\nWalk-forward test after {replay.WARMUP} warmup slates. {truth.date.nunique()} slates, {len(truth):,} graded lines.")
    print(f"{'Model':18s} {'Brier':>8s} {'Nov':>8s} {'Dec':>8s} {'Picks':>6s} {'Top 10':>9s} {'Nov':>8s} {'Dec':>8s}")
    for model in models:
        error = (truth[model] - truth.won).pow(2)
        returns = {d: replay.singles(x, model, 10, 0.0) for d, x in scored.groupby("date")}
        units = pd.Series({d: sum(values) for d, values in returns.items()})
        nov, dec = truth.date.str[5:7].eq("11"), truth.date.str[5:7].eq("12")
        print(f"{model:18s} {error.mean():8.5f} {error[nov].mean():8.5f} {error[dec].mean():8.5f}"
              f" {sum(map(len, returns.values())):6d} {units.sum():+8.2f}u {units[units.index.str[5:7] == '11'].sum():+7.2f}u"
              f" {units[units.index.str[5:7] == '12'].sum():+7.2f}u")


def main():
    rows, cards = sample()
    shooters, defense, games = shot_history()
    print(f"{len(rows):,} unique two-sided main lines and {games} games in the ESPN shot cache.", flush=True)
    rows = add_features(rows, log_history(), shooters, defense)
    report(*predictions(rows))
    print("\nCurrent card with and without the head-to-head cutoff. Retrospective v3 rules and blend.")
    replay.summary(cards)


if __name__ == "__main__":
    main()
