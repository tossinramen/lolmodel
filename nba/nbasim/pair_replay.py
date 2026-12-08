"""Replay two picks per slate and compare forecast changes against the existing prop card.

    python -m nbasim.pair_replay

Uses FanDuel/DraftKings archived lines throughout. A fixed 3x payout is hypothetical.
"""
from collections import Counter
import math

import numpy as np
import pandas as pd
from scipy.special import expit, logit

from . import data, prop_tuning as tuning, run, top20, toppicks_replay as replay

TUNES = {"v3 + opponent": ["opp"], "v3 + teammate absence": ["missing_usage", "on_off"],
         "v3 + both": ["opp", "missing_usage", "on_off"]}
NEUTRAL_ABSENCE = (0.0, np.zeros(len(replay.STATS)))


def absent_teammates(date, board, history):
    """Use the archived injury report and box scores from before the slate."""
    tags = {}
    for game in board.get("injury_games", []):
        gid = f"{date}_{game['away']}_{game['home']}"
        for team, players in game["teams"].items():
            tags[gid, team] = {str(p["pid"]): 1 - run.p_play_of(p["status"]) for p in players
                               if p.get("pid") and run.p_play_of(p["status"]) <= .15}
    prior = history[history.GAME_DATE < date].groupby(["TEAM_ABBREVIATION", "pid"]).tail(25)
    by_team = {team: group for team, group in prior.groupby("TEAM_ABBREVIATION")}
    effects = {}
    for (gid, team), players in tags.items():
        if not players or team not in by_team:
            continue
        past = by_team[team]
        usage = past.groupby("pid").agg(min=("MIN", "mean"), use=("use", "mean"), n=("MIN", "size"))
        likely_out = usage[(usage.n >= 8) & (usage["min"] >= 25) & usage.index.isin(players)]
        if likely_out.empty:
            continue
        primary = likely_out.use.idxmax()
        primary_history = past[past.pid.eq(primary)]
        primary_games = set(primary_history.GAME_ID)
        earliest = primary_history.GAME_DATE.min()
        total_usage = sum(float(usage.loc[pid, "use"]) * players[pid] for pid in likely_out.index)
        for pid, played in past.groupby("pid"):
            if pid == primary:
                continue
            # Restrict comparisons to games after that teammate first appeared with this club.
            played = played[played.GAME_DATE >= earliest]
            off = played[~played.GAME_ID.isin(primary_games)]
            on = played[played.GAME_ID.isin(primary_games)]
            shift = np.zeros(len(replay.STATS))
            if len(off) >= 3 and len(on) >= 3:
                for k, parts in enumerate(tuning.PARTS.values()):
                    cols = [tuning.BOX[i] for i in parts]
                    on_mean = on[cols].sum(axis=1).mean()
                    new_mean = (off[cols].to_numpy().sum() + 6 * on_mean) / (len(off) + 6)
                    shift[k] = 4 * np.clip(math.log((new_mean + 1) / (on_mean + 1)), -.4, .4)
            effects[gid, pid] = (min(total_usage / 20, 2), shift)
    return effects


def samples(box, teams):
    history = pd.concat([pd.read_parquet(data.CACHE / f"P_logs_{s}.parquet",
                                        columns=["GAME_DATE", "GAME_ID", "TEAM_ABBREVIATION", "PLAYER_ID", "MIN",
                                                 "FGA", "FTA", "TOV", *tuning.BOX]) for s in data.SEASONS[-2:]])
    history = history[history.MIN > 0].sort_values("GAME_DATE")
    history = history.assign(pid=history.PLAYER_ID.astype(str), use=history.FGA + .44 * history.FTA + history.TOV)
    frames, original = [], {}
    for date, games, board in tuning.settled_snapshots(teams):
        rows = tuning.main_quotes(date, games, board, box)
        if rows.empty:
            continue
        feeds = absent_teammates(date, board, history)
        info = [feeds.get((r.gid, r.pid), NEUTRAL_ABSENCE) for r in rows.itertuples()]
        rows["missing_usage"] = [value for value, _ in info]
        rows["on_off"] = [shift[replay.STATS.index(cat)] for cat, (_, shift) in zip(rows.stat, info)]
        frames.append(rows)
        original[date] = top20.candidates_for(games, board["props"], date, board)
    rows = pd.concat(frames, ignore_index=True).dropna(subset=["team"]).reset_index(drop=True)
    return rows, original


def compare_probabilities(rows):
    """Fit only on earlier dated outcomes, with the v3 probability as a fixed baseline."""
    rows = rows.copy()
    upper = rows.sim.ge(.5).to_numpy()
    sim = rows.sim.to_numpy()
    market = rows.market.to_numpy()
    rows["v3"] = [top20.blended(p, m) if over else 1 - top20.blended(1 - p, 1 - m)
                  for p, m, over in zip(sim, market, upper)]
    base = logit(rows.v3.to_numpy())
    cal_model = tuning.calibration_design(rows)
    cal_prior = np.r_[40, 40, np.repeat(200, len(replay.STATS) * 2)]
    variants = {"calibrated": (np.zeros(len(rows)), cal_model, cal_prior)}
    for name, columns in TUNES.items():
        variants[name] = (base, rows[columns].to_numpy(float), np.full(len(columns), 80))
    for name, (offset, x, ridge) in variants.items():
        rows[name] = np.nan
        for date in rows.date.unique()[replay.WARMUP:]:
            train = (rows.date.lt(date) & rows.actual.notna()).to_numpy()
            test = rows.date.eq(date).to_numpy()
            beta = replay.fit(offset[train], x[train], rows.won.to_numpy(float)[train], np.ones(train.sum()), ridge)
            rows.loc[test, name] = expit(offset[test] + x[test] @ beta)
    return rows


def side_prob(pick, p_over):
    return p_over if pick["side"] == "over" else 1 - p_over


def card(picks, predicted, model):
    reranked = []
    for pick in picks:
        key = (pick["gid"], pick["pid"], pick["cat"], pick["line"])
        row = predicted.get(key)
        updated = dict(pick)
        if row is not None and model != "current v3":
            if model == "calibration in v3":
                p = top20.blended(side_prob(pick, row["calibrated"]), side_prob(pick, row["market"]))
            else:
                # Transfer the learnt probability adjustment onto the same production baseline.
                shift = logit(side_prob(pick, row[model])) - logit(side_prob(pick, row["v3"]))
                p = expit(logit(pick["pb"]) + shift)
            updated.update(pb=p, ev=p * top20._dec(pick["o"]) - 1)
        reranked.append(updated)
    return [p for p in top20.rank_picks(reranked) if p["ev"] > 0][:10]


def pair(picks, distinct_games=False):
    """Select players from two teams. Different games reduce shared game-script exposure."""
    if not picks:
        return []
    first = picks[0]
    for other in picks[1:]:
        if other["pid"] != first["pid"] and other["t"] != first["t"] and (not distinct_games or other["gid"] != first["gid"]):
            return [first, other]
    return []


def confidence_pair(day, model):
    # Main lines close to a coin flip at a no-vig sportsbook consensus.
    picks = []
    for row in day[day.market.between(.45, .55)].to_dict("records"):
        p = row[model]
        side = "over" if p >= .5 else "under"
        if not pd.isna(row[side]) and not pd.isna(p):
            picks.append(dict(pid=row["pid"], gid=row["gid"], t=row["team"], cat=row["stat"], line=row["line"], side=side,
                              p=max(p, 1 - p)))
    return pair(sorted(picks, key=lambda x: -x["p"]), distinct_games=True)


def pair_result(date, picks, box):
    if len(picks) != 2:
        return "skip"
    return "".join(sorted(top20.box_result(box.get((date, p["pid"]), {}).get(p["cat"]), p["line"], p["side"]) for p in picks))


def pair_summary(label, results):
    r = Counter(results.values())
    clean = sum(r[k] for k in ("WW", "LW", "LL"))
    if clean:
        print(f"{label:34s}  both {r['WW']:2d}/{clean:<2d} ({r['WW']/clean:.1%}), split {r['LW']:2d}, neither {r['LL']:2d}, "
              f"refunds/ties {len(results)-clean-r['skip']:2d}, skipped {r['skip']:2d}, hypothetical 3x {3*r['WW']-clean:+d}u on clean entries")


def main():
    box, teams = replay.box_scores()
    logged = {d: r for d, r in top20._read()["days"].items() if r.get("done") and not r.get("invalid")}
    recorded = {d: top20.counted(r)[:2] for d, r in logged.items()}
    pair_summary("First two recorded picks", {d: pair_result(d, p, box) for d, p in recorded.items()})
    pair_summary("Only actually posted (no backfills)", {d: pair_result(d, p, box) for d, p in recorded.items()
                                                           if not logged[d].get("backfill")})
    pair_summary("Recorded pair, two teams only", {d: pair_result(d, p, box) for d, p in recorded.items()
                                                  if len(p) == 2 and p[0]["t"] != p[1]["t"]})
    print(f"Recorded first pairs using the same team: {sum(len(p) == 2 and p[0]['t'] == p[1]['t'] for p in recorded.values())}", flush=True)

    rows, candidates = samples(box, teams)
    print(f"\n{rows.date.nunique()} slates and {len(rows):,} main lines. Prior injury reports supplied measurable teammate absences on "
          f"{rows.missing_usage.gt(0).sum():,} lines.", flush=True)
    rows = tuning.add_features(rows, tuning.log_history(), pd.DataFrame(), pd.DataFrame())
    rows = compare_probabilities(rows)
    pairs, monthly, returns = {}, {}, {}
    for date, day in rows.groupby("date"):
        ranks = top20.rank_picks(candidates[date])
        pairs.setdefault("v3 first two (all slates)", {})[date] = pair_result(date, ranks[:2], box)
        positive = [p for p in ranks if p["ev"] > 0][:top20.CARD_SIZE]
        pairs.setdefault("v3 two teams (all slates)", {})[date] = pair_result(date, pair(positive), box)
        pairs.setdefault("raw confidence (all slates)", {})[date] = pair_result(date, confidence_pair(day, "sim"), box)
        if day.calibrated.isna().all():
            continue
        for model in ("sim", "calibrated", "v3", "v3 + opponent", "v3 + teammate absence", "v3 + both"):
            pairs.setdefault(f"confidence by {model}", {})[date] = pair_result(date, confidence_pair(day, model), box)
        predictions = {(r["gid"], r["pid"], r["stat"], r["line"]): r for r in day.to_dict("records")}
        returns[date] = {}
        for model in ("current v3", "calibration in v3", *TUNES):
            singles = card(candidates[date], predictions, model)
            returns[date][model] = replay.fixed_picks(singles, date, box, 10)
            pairs.setdefault(f"{model} first two different teams", {})[date] = pair_result(date, pair(singles), box)
    print("\nPairs from archived pre-tip boards")
    for model, outcomes in pairs.items():
        pair_summary(model, outcomes)
        monthly[model] = Counter((d[5:7], result) for d, result in outcomes.items())
    for model in ("v3 two teams (all slates)", "confidence by sim", "confidence by calibrated",
                  "current v3 first two different teams", "v3 + opponent first two different teams"):
        print(model, {m: [monthly[model][m, x] for x in ("WW", "LW", "LL", "skip")] for m in ("11", "12")})
    print("\nSingles at the archived sportsbook price. All variants use identical v3 filters.")
    replay.summary(returns)


if __name__ == "__main__":
    main()
