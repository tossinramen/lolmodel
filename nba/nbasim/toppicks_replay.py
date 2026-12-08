"""Offline replay of pre-tip prop snapshots using cached box scores.

    cd nba
    python -m nbasim.toppicks_replay
"""
import argparse
from collections import defaultdict
from datetime import datetime
import json
import subprocess

import numpy as np
import pandas as pd
from scipy.optimize import minimize
from scipy.special import expit, logit

from nbaprops import config
from . import data, top20
from .seal import unseal

PUBLIC = "lol-site/public"
BOOKS = ("FD", "DK")
WARMUP = 10
STATS = ("pts", "reb", "ast", "pr", "pa", "pra", "ra")


def snapshots():
    """Last same-day snapshot where both the scrape and commit preceded the first tip."""
    chosen = {}
    path = f"{PUBLIC}/nba_sims.json"
    for line in top20._git("log", "--format=%H %cI", "--", path).decode().splitlines():
        sha, committed = line.split()
        commit_time = datetime.fromisoformat(committed)
        date = commit_time.astimezone(config.ET).date().isoformat()
        if date in chosen and chosen[date][0] >= commit_time:
            continue
        try:
            board = json.loads(top20._git("show", f"{sha}:{PUBLIC}/board.json"))
        except subprocess.CalledProcessError:
            continue
        if board["meta"].get("today") != date or not any(
                row.get("main") and row["game"].startswith(date + "_") for row in board.get("props", [])):
            continue
        tips = [datetime.fromisoformat(g["tipoff"]) for g in board["games"] if g["date"] == date and g.get("tipoff")]
        if not tips or commit_time >= min(tips):
            continue
        obj = json.loads(top20._git("show", f"{sha}:{path}"))
        sims = unseal(obj) if obj.get("sealed") else obj
        if not any(g["date"] == date for g in sims["games"]):
            continue
        chosen[date] = (commit_time, sims["games"], board)
    return chosen


def box_scores():
    p = pd.read_parquet(data.CACHE / f"P_logs_{data.CURRENT}.parquet")
    box, teams = {}, defaultdict(set)
    for row in p.itertuples():
        date = str(row.GAME_DATE)[:10]
        teams[date].add(row.TEAM_ABBREVIATION)
        if row.MIN > 0:
            a, b, c = row.PTS, row.REB, row.AST
            box[date, str(row.PLAYER_ID)] = dict(zip(STATS, (a, b, c, a + b, a + c, a + b + c, b + c)))
    return box, teams


def candidates(date, games, board, box):
    sims = {}
    for game in games:
        if game["date"] != date:
            continue
        for player in game["players"]:
            if player.get("plays", 1.0) >= 0.9:
                for prop in player["props"]:
                    sims[game["id"], str(player["pid"]), prop["cat"], prop["line"]] = prop["over"]
    rows = []
    for r in board["props"]:
        gid, pid, stat, line = r["game"], str(r["pid"]), r["cat"], r["line"]
        sim = sims.get((gid, pid, stat, line))
        if stat not in STATS or sim is None or line % 1 != 0.5:
            continue
        actual = box.get((date, pid), {}).get(stat)
        quotes = {q["b"]: q for q in r["books"] if q["b"] in BOOKS}
        prices = {book: tuple(top20._dec(q[s]) if q.get(s) else np.nan for s in ("o", "u"))
                  for book, q in quotes.items()}
        fair = [u / (o + u) for o, u in prices.values() if np.isfinite(o + u)]
        for book, (over, under) in prices.items():
            if not np.isfinite(over) and not np.isfinite(under):
                continue
            market = np.mean(fair) if fair else (1 / over if np.isfinite(over) else 1 - 1 / under)
            rows.append((date, gid, pid, stat, line, book, over, under, bool(fair), bool(r["main"]), sim, market, actual))
    return rows


def design(rows):
    market = logit(rows.market.clip(.01, .99).to_numpy())
    model = logit(rows.sim.clip(.01, .99).to_numpy())
    by_stat = np.column_stack([rows.stat.eq(stat) for stat in STATS]).astype(float)
    x = np.column_stack([np.ones(len(rows)), market, model - market, by_stat, (model - market)[:, None] * by_stat])
    return market, x


def fit(market, x, y, weight, ridge=None):
    """Fit a residual around market probability and shrink category adjustments toward zero."""
    if ridge is None:
        ridge = np.r_[40, 40, 40, np.repeat(200, len(STATS) * 2)]

    def objective(beta):
        z = market + x @ beta
        return (weight @ (np.logaddexp(0, z) - y * z) + .5 * ((ridge * beta) @ beta),
                x.T @ (weight * (expit(z) - y)) + ridge * beta)

    return minimize(objective, np.zeros(x.shape[1]), jac=True, method="L-BFGS-B").x


def predictions(rows):
    """Expanding and trailing-window fits, excluding today's outcomes in both."""
    rows = rows.copy()
    rows["won"] = rows.actual.gt(rows.line)
    rows["expanding"] = np.nan
    rows["recent"] = np.nan
    market, x = design(rows)
    y = rows.won.to_numpy(float)
    # Repeated quotes and deeply populated alt ladders should not dominate the fit.
    keys = ["date", "gid", "pid", "stat", "paired"]
    weight = 1 / rows.groupby(keys).book.transform("size").to_numpy()
    for date in rows.date.unique():
        cut = (pd.Timestamp(date) - pd.Timedelta(days=21)).date().isoformat()
        for paired in (True, False):
            market_type = rows.paired.eq(paired)
            test = (market_type & rows.date.eq(date)).to_numpy()
            prev = market_type & rows.date.lt(date) & rows.actual.notna()
            for name, train in (("expanding", prev), ("recent", prev & rows.date.ge(cut))):
                if rows.loc[train, "date"].nunique() < WARMUP:
                    continue
                train = train.to_numpy()
                beta = fit(market[train], x[train], y[train], weight[train])
                rows.loc[test, name] = expit(market[test] + x[test] @ beta)
    return rows


def singles(day, model, limit, edge=None):
    rows = day[day.paired & day.main]
    offers = []
    for side in ("over", "under"):
        x = rows[rows[side].notna()].copy()
        prob = x[model] if side == "over" else 1 - x[model]
        x["ev"] = x[side] * prob - 1
        x["price"] = x[side]
        x["result"] = np.where(x.actual.isna(), "V", np.where(x.won == (side == "over"), "W", "L"))
        offers.append(x)
    picks = pd.concat(offers).dropna(subset=["ev"]).sort_values("ev", ascending=False).drop_duplicates("pid")
    if edge is not None:
        picks = picks[picks.ev >= edge]
    return [settle(r.price, r.result) for r in picks.head(limit).itertuples()]


def settle(price, result):
    return price - 1 if result == "W" else -1 if result == "L" else 0


def parlay(day, model, edge=None):
    """One two-leg alt-over parlay using one book, separate games and 2.00–2.20 decimal."""
    best = None
    for _, rows in day[~day.main & day.over.between(1.20, 1.85)].groupby("book"):
        rows = rows.dropna(subset=[model]).copy()
        if len(rows) < 2:
            continue
        # Any leg with a given price and game can be replaced by its highest-probability peer.
        rows = rows.sort_values(model, ascending=False).drop_duplicates(["gid", "over"])
        odds, p = rows.over.to_numpy(), rows[model].to_numpy()
        price = odds[:, None] * odds
        game = rows.gid.to_numpy()
        valid = np.triu((game[:, None] != game) & (price >= 2) & (price <= 2.20), 1)
        if not valid.any():
            continue
        ev = np.where(valid, (p[:, None] * p) * price - 1, -np.inf)
        i, j = np.unravel_index(ev.argmax(), ev.shape)
        if best is None or ev[i, j] > best[0]:
            best = (ev[i, j], rows.iloc[[i, j]])
    if best is None or (edge is not None and best[0] < edge):
        return []
    legs = best[1].dropna(subset=["actual"])
    return [legs.over.prod() - 1 if legs.won.all() else -1]


def fixed_picks(picks, date, box, count):
    returns = []
    for x in picks[:count]:
        a = box.get((date, x["pid"]), {}).get(x["cat"])
        returns.append(settle(top20._dec(x["o"]), top20.box_result(a, x["line"], x["side"])))
    return returns


def v3_results(picks, date, box):
    bets = {f"v3 top {n}": fixed_picks(picks, date, box, n) for n in (5, 10, 20)}
    for name, edge in (("v3 positive (max 10)", 0), ("v3 2%+ (max 10)", .02)):
        qualified = [p for p in picks if p["ev"] > edge]
        bets[name] = fixed_picks(qualified, date, box, 10)
    return bets


def summary(results):
    windows = {"all tested": lambda d: True, "October": lambda d: d[5:7] == "10",
               "November": lambda d: d[5:7] == "11", "December": lambda d: d[5:7] == "12"}
    for title, window in windows.items():
        days = [d for d in sorted(results) if window(d)]
        if not days:
            continue
        print(f"\n{title} ({len(days)} slates)")
        for strategy in results[days[0]]:
            daily = [results[d][strategy] for d in days]
            flat = [r for slate in daily for r in slate]
            if flat:
                total = sum(flat)
                path = np.r_[0, np.cumsum([sum(slate) for slate in daily])]
                drawdown = (np.maximum.accumulate(path) - path).max()
                print(f"  {strategy:24s} {len(flat):4d} picks / {sum(map(bool, daily)):2d} days"
                      f"  {total:+7.2f}u   {total / len(flat):+6.1%} ROI   {drawdown:5.1f}u drawdown")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--baseline-only", action="store_true", help="skip the alternative models and parlay replay")
    mode.add_argument("--forward", action="store_true", help="compare the website cards on the same graded slates")
    args = parser.parse_args()
    box, teams = box_scores()
    logged = top20._read()["days"]
    if args.forward:
        slates = {}
        for d, rec in logged.items():
            cards = top20.site_cards(rec)
            if not cards or rec.get("invalid") or any(not p.get("result") for picks in cards.values() for p in picks):
                continue
            slates[d] = {label: fixed_picks(picks, d, box, len(picks)) for label, picks in cards.items()}
        if slates:
            summary(slates)
        else:
            print("No fully graded forward cards yet.")
        return
    print("\nLogged cards at saved prices, box-score settlement (includes October backfills)")
    summary({d: {f"logged first {n}": fixed_picks(top20.counted(r), d, box, n) for n in (5, 10, 20)}
             for d, r in logged.items() if r.get("done") and not r.get("invalid")})
    snapshots_by_day = snapshots()
    data_rows, baselines = [], {}
    for date, (_, games, board) in sorted(snapshots_by_day.items()):
        slate = [g for g in board["games"] if g["date"] == date]
        if any(g["away"] not in teams[date] or g["home"] not in teams[date] for g in slate):
            continue
        if not args.baseline_only:
            data_rows.extend(candidates(date, games, board, box))
        baselines[date] = top20.picks_for(games, board["props"], date, board)
    if args.baseline_only:
        print("\nArchived v3 replay, including calibration warmup slates")
        summary({date: v3_results(picks, date, box) for date, picks in baselines.items() if picks})
        return
    rows = pd.DataFrame(data_rows, columns=["date", "gid", "pid", "stat", "line", "book", "over", "under", "paired",
                                             "main", "sim", "market", "actual"])
    rows = predictions(rows)
    print(f"{len(baselines)} graded slates, {len(rows):,} quotes. First {WARMUP} priced slates warm up calibration.")
    results = {}
    for date, day in rows.groupby("date"):
        if day["expanding"].isna().all():
            continue
        bets = v3_results(baselines[date], date, box)
        for model in ("market", "expanding", "recent"):
            bets[f"{model} top 5"] = singles(day, model, 5)
            bets[f"{model} top 20"] = singles(day, model, 20)
            bets[f"{model} 2%+ (max 10)"] = singles(day, model, 10, .02)
        for model in ("expanding", "recent"):
            bets[f"{model} alt parlay"] = parlay(day, model)
            bets[f"{model} alt parlay 2%+"] = parlay(day, model, .02)
        results[date] = bets
    summary(results)


if __name__ == "__main__":
    main()
