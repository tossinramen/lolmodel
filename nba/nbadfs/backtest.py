"""Walk-forward check of the DraftKings projections, and the fit of what project.py corrects.

Every game of a season is simmed from what was known before it (rates as of that day, the
players who dressed, the closing spread and total) and each player's sims are graded
against his real box score in DraftKings points. From that:

  bench     players the sims give few minutes play fewer still (the ones who dress but
            barely get in) -> a scale on the projection by sim minutes
  spread    are the sims' ranges honest? (how often the real score lands inside the 50% and
            80% ranges) -> ROLE_SD, the game-to-game swing added to each player's whole line
  market    on the games with stored sportsbook prices (The Odds API pull): does pulling the
            sims toward the prop lines help, and how far -> MKT_W
  no line   players the books do not price: are their projections honest?

    python -m nbadfs.backtest                      # 2025-26: sims (cached after the first run), report, calib.json
    python -m nbadfs.backtest --season 2024-25 --check    # another season scored with the fitted calib.json (no refit)
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

from nbasim import data, model, params as PR, sim

from . import project as PJ

CALIB = Path(__file__).with_name("calib.json")
MIN_KNOTS = [3, 6, 9, 12, 15, 18, 21, 24, 28, 32, 36]
NOLINE_KNOTS = [11, 17]            # unpriced players: full projection up to 11, the fitted scale from 17 up


def simulate(season, n_sims, workers, log=print):
    """Sims for every game of the season -> (meta frame, stats uint8 [rows, sims, 7] in PJ.STATS order)."""
    meta_path = data.CACHE / f"dfs_bt_{season}.parquet"
    stats_path = data.CACHE / f"dfs_bt_{season}_stats.npy"
    if meta_path.exists() and stats_path.exists():
        M = pd.read_parquet(meta_path)
        S = np.load(stats_path, mmap_mode="r")
        if S.shape[1] == n_sims and len(S) == len(M):
            return M, S
    PR.PREV_SEASON_W = PJ.MIN_PREV_W
    i = data.SEASONS.index(season)
    seasons = data.SEASONS[max(0, i - 1):i + 1]
    P, T, L = data.player_logs(seasons), data.team_logs(seasons), data.all_lines(seasons)
    G = model.build_games(P, T, L)
    book = PR.PlayerBook(P)
    G = G[G.season == season].copy()
    played = P[P.MIN > 0].groupby(["GAME_ID", "TEAM_ABBREVIATION"]).PLAYER_ID.apply(list).to_dict()
    actual = P.drop_duplicates(["GAME_ID", "PLAYER_ID"]).set_index(["GAME_ID", "PLAYER_ID"])
    G["wk"] = pd.to_datetime(G.date).dt.to_period("W").astype(str)
    rows, stats = [], []
    t0 = time.time()
    for wk, gw in G.groupby("wk", sort=True):
        games, metas, markets = [], [], []
        for r in gw.itertuples():
            ros = {r.home: played.get((r.game_id, r.home), []), r.away: played.get((r.game_id, r.away), [])}
            games.append(sim.build_game(book, T, r.date, r.home, r.away, ros, neutral=r.neutral))
            metas.append(r)
            markets.append(None if pd.isna(r.home_line) or pd.isna(r.total) else {"spread": -float(r.home_line), "total": float(r.total)})
        base = int(pd.Timestamp(gw.date.min()).strftime("%Y%m%d"))
        sim.anchor(games, markets, workers, base)
        res = sim.simulate(games, n_sims, workers, base + 17)
        for g, r, (sc, st) in zip(games, metas, res):
            for side in g.sides:
                for p in side.players:
                    pid = p["pid"]
                    if (r.game_id, pid) not in actual.index:
                        continue
                    y = actual.loc[(r.game_id, pid)]
                    pi = g.pidx[pid]
                    raw = st[:, [pi * sim.E.NSTAT + c for c in PJ.COL]]
                    stats.append(np.clip(raw, 0, 255).astype(np.uint8))
                    rows.append({"game_id": r.game_id, "date": r.date, "pid": int(pid), "team": side.team,
                                 "home": side.team == r.home, "min_in": float(p["min"]), "games_in": int(p.get("games", 0)),
                                 "min_m": float(st[:, pi * sim.E.NSTAT + sim.E.MIN].mean()), "min_act": float(y.MIN),
                                 "pts": float(y.PTS), "reb": float(y.REB), "ast": float(y.AST), "stl": float(y.STL),
                                 "blk": float(y.BLK), "tov": float(y.TOV), "fg3m": float(y.FG3M),
                                 "spread": None if pd.isna(r.home_line) else float(r.home_line), "total": None if pd.isna(r.total) else float(r.total)})
        log(f"  {wk}: {len(games)} games ({time.time() - t0:.0f}s)")
    M = pd.DataFrame(rows)
    S = np.stack(stats)
    M.to_parquet(meta_path)
    np.save(stats_path, S)
    return M, S


def history(M, season):
    """Adds what a player had done before each game this season: games, average DraftKings points, minutes."""
    P = data.player_logs([season])
    P = P[P.MIN > 0].sort_values(["PLAYER_ID", "GAME_DATE"]).copy()
    P["dk"] = PJ.dk_points(P[["PTS", "REB", "AST", "STL", "BLK", "TOV", "FG3M"]].to_numpy(dtype=np.float32))
    g = P.groupby("PLAYER_ID")
    P["n_season"] = g.cumcount()
    P["avg_season"] = g.dk.transform(lambda s: s.shift().expanding().mean())
    P["avg_l10"] = g.dk.transform(lambda s: s.shift().rolling(10, min_periods=1).mean())
    P["min_season"] = g.MIN.transform(lambda s: s.shift().expanding().mean())
    P["form"] = g.dk.transform(lambda s: s.rolling(10, min_periods=3).mean())      # including that game
    M = M.merge(P[["GAME_ID", "PLAYER_ID", "n_season", "avg_season", "avg_l10", "min_season"]],
                left_on=["game_id", "pid"], right_on=["GAME_ID", "PLAYER_ID"], how="left").drop(columns=["GAME_ID", "PLAYER_ID"])
    # star out: a regular (in 3+ of the team's last 5 games) averaging 30+ DraftKings points who sat this one
    form = {(p, gm): f for p, gm, f in zip(P.PLAYER_ID, P.GAME_ID, P.form)}
    out = {}
    for team, x in P.groupby("TEAM_ABBREVIATION"):
        gids = x.drop_duplicates("GAME_ID").sort_values("GAME_DATE").GAME_ID.tolist()
        by_game = x.groupby("GAME_ID").PLAYER_ID.apply(set).to_dict()
        for i, gid in enumerate(gids):
            recent = gids[max(0, i - 5):i]
            if len(recent) < 3:
                continue
            seen = {}
            for r in recent:
                for p in by_game[r]:
                    seen.setdefault(p, []).append(r)
            stars = [p for p, rs in seen.items() if len(rs) >= 3 and p not in by_game[gid] and (form.get((p, rs[-1])) or 0) >= 30]
            out[(gid, team)] = len(stars)
    M["star_out"] = [out.get(k, 0) for k in zip(M.game_id, M.team)]
    return M


def score(name, proj, y, log):
    e = proj - y
    log(f"  {name:<40} MAE {np.abs(e).mean():5.2f}   bias {e.mean():+5.2f}   corr {np.corrcoef(proj, y)[0, 1]:.3f}   n={len(y):,}")
    return float(np.abs(e).mean())


def fit_bench(M, proj, y):
    """Scale on the projection by sim minutes: sum of real points / sum of projected, at knots."""
    f = []
    for k in MIN_KNOTS:
        w = np.clip(1 - np.abs(M.min_m.to_numpy() - k) / 4.0, 0, None)            # triangular window, 4 minutes wide
        f.append(float((w * y).sum() / max((w * proj).sum(), 1e-9)) if w.sum() > 50 else 1.0)
    return [round(min(max(v, 0.85), 1.15), 4) for v in f]


def game_terms(M):
    """Per row: the game's total minus the season's average total, and the points his team is favoured by
    (0 where the game has no closing line). M.spread is the home line: negative = home favoured."""
    tot, line = M.total.to_numpy(dtype=float), M.spread.to_numpy(dtype=float)
    has = ~np.isnan(tot) & ~np.isnan(line)
    ref = np.nanmean(M.drop_duplicates("game_id").total.to_numpy(dtype=float))
    return np.where(has, tot - ref, 0.0), np.where(has, np.where(M.home.to_numpy(), -line, line), 0.0)


def fit_game(p, y, dev, fav, minutes):
    """PJ.game_scale's four numbers by least squares: the total's slope first, then - on what is left -
    big roles on underdogs, big roles on favourites and small roles, each against how lopsided the spread is."""
    k = float((p * dev * (y - p)).sum() / max(((p * dev) ** 2).sum(), 1e-9))
    p1 = p * (1 + k * dev)
    ramp = np.clip((np.abs(fav) - PJ.LOPSIDED[0]) / (PJ.LOPSIDED[1] - PJ.LOPSIDED[0]), 0.0, 1.5)
    big, small = np.clip((minutes - 24.0) / 6.0, 0.0, 1.0), np.clip((18.0 - minutes) / 6.0, 0.0, 1.0)
    coef = lambda g, m: float((g[m] * (y - p1)[m]).sum() / max((g[m] ** 2).sum(), 1e-9))
    return [round(k, 5), round(-coef(p1 * ramp * big, fav < 0), 4), round(-coef(p1 * ramp * big, fav > 0), 4),
            round(coef(p1 * ramp * small, np.ones(len(p), dtype=bool)), 4)]


def game_report(M, proj, y, dev, fav, log, label):
    q = np.quantile(dev[dev != 0], [0.2, 0.4, 0.6, 0.8])
    b = np.digitize(dev, q)
    log(f"  {label}: bias by the game's total, lowest fifth to highest: "
        + "  ".join(f"{(proj[(b == i) & (dev != 0)].sum() / y[(b == i) & (dev != 0)].sum() - 1):+.1%}" for i in range(5)))
    mins = M.min_m.to_numpy()
    for name, m in [("big roles (30+ sim minutes)", mins >= 30), ("small roles (under 18)", mins < 18)]:
        log(f"  {label}: {name}, by points his team is favoured by (-12 or worse, -12..-6, -6..6, 6..12, 12+): "
            + "  ".join(f"{(proj[m & (fav > lo) & (fav <= hi)].sum() / max(y[m & (fav > lo) & (fav <= hi)].sum(), 1e-9) - 1):+.1%}"
                        for lo, hi in [(-99, -12), (-12, -6), (-6, 6), (6, 12), (12, 99)]))


def pit(x, y, u):
    """Where the real score sits in a player's sims: rows of x are sims per player."""
    return (x < y[:, None]).mean(axis=1) + u * (x == y[:, None]).mean(axis=1)


def spread_report(X, y, proj, log, label):
    u = np.random.default_rng(3).random(len(y))
    p = pit(X, y, u)
    log(f"  {label:<16} in 50% range {np.mean((p > .25) & (p < .75)):.1%}   in 80% {np.mean((p > .1) & (p < .9)):.1%}   "
        f"below 10th {np.mean(p < .1):.1%}   above 90th {np.mean(p > .9):.1%}   above 97.5th {np.mean(p > .975):.1%}")
    return float(np.mean((p > .1) & (p < .9))), float(np.mean(p > .9))


def market_table(season, M, S):
    """Stored sportsbook lines -> {row index: {cat: [(line, chance over, weight)]}} for the games that have them."""
    from nbasim import odds_api
    path = odds_api.CACHE / f"props_{season}.parquet"
    if not path.exists():
        return {}
    from nbasim import props_bt
    i = data.SEASONS.index(season)
    seasons = data.SEASONS[max(0, i - 1):i + 1]
    P, T, L = data.player_logs(seasons), data.team_logs(seasons), data.all_lines(seasons)
    G = model.build_games(P, T, L)
    D = pd.read_parquet(path)
    D = D[D.cat.isin(["pts", "reb", "ast", "pra"])]
    D, _ = props_bt.attach_ids(D, G, P)
    D = D[D.pid.notna()]
    D["imp"] = np.where(D.price > 0, 100 / (D.price + 100), -D.price / (-D.price + 100))
    row_of = {(g, p): i for i, (g, p) in enumerate(zip(M.game_id, M.pid))}
    out = {}
    for (g, pid, cat, line), x in D.groupby(["game_id", "pid", "cat", "line"]):
        ri = row_of.get((g, int(pid)))
        if ri is None:
            continue
        ls, ws = [], []
        for _, xb in x.groupby("book"):
            o, u = xb[xb.side == "Over"].imp, xb[xb.side == "Under"].imp
            if len(o) and len(u):
                ls.append(PJ._logit(o.mean() / (o.mean() + u.mean())))
                ws.append(2.0)
            elif len(o):
                ls.append(PJ._logit(o.mean()) - PJ.ONE_SIDED)
                ws.append(1.0)
            elif len(u):
                ls.append(-(PJ._logit(u.mean()) - PJ.ONE_SIDED))
                ws.append(1.0)
        if not ls:
            continue
        p = 1 / (1 + np.exp(-np.average(ls, weights=ws)))
        if PJ.P_LINE[0] <= p <= PJ.P_LINE[1]:
            out.setdefault(ri, {}).setdefault(cat, []).append((float(line), float(p), float(sum(ws))))
    return out


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--season", default="2025-26")
    ap.add_argument("--sims", type=int, default=400)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    ap.add_argument("--check", action="store_true", help="score the saved calib.json on this season instead of refitting")
    args = ap.parse_args()
    data.REUSE = 10 ** 9
    lines = []

    def log(s=""):
        print(s, flush=True)
        lines.append(s)
    M, S = simulate(args.season, args.sims, args.workers, log)
    M = history(M, args.season)
    y = PJ.dk_points(M[PJ.STATS].to_numpy(dtype=np.float32)).astype(float)
    X = np.empty((len(M), S.shape[1]), dtype=np.float32)
    for s in range(0, len(M), 4000):
        X[s:s + 4000] = PJ.dk_points(np.asarray(S[s:s + 4000], dtype=np.float32))
    raw = X.mean(axis=1).astype(float)
    log(f"\n{args.season}: {len(M):,} player-games in {M.game_id.nunique():,} games, {S.shape[1]} sims each "
        f"(last season's minutes at {PJ.MIN_PREV_W} weight)")

    # ---------------------------------------------------------------- the mean
    log("\nPROJECTION vs REAL DraftKings points (players who played)")
    score("sims, as they come", raw, y, log)
    old = json.loads(CALIB.read_text()) if CALIB.exists() else {}
    bench = old.get("bench") if args.check and old else fit_bench(M, raw, y)
    fb = np.interp(M.min_m.to_numpy(), MIN_KNOTS, bench)
    proj = raw * fb
    score("sims + bench scale", proj, y, log)
    # the game's line: how far the total and a lopsided spread move scoring beyond what the sims carry
    dev, fav = game_terms(M)
    gk = [old.get(k, 0.0) for k in ("total_k", "dog_k", "fav_k", "bench_k")] if args.check and old else fit_game(proj, y, dev, fav, M.min_m.to_numpy())
    PJ.TOTAL_K, PJ.DOG_K, PJ.FAV_K, PJ.BENCH_K = gk
    game_report(M, proj, y, dev, fav, log, "before")
    fb = fb * PJ.game_scale(dev, fav, M.min_m.to_numpy())
    proj = raw * fb
    log(f"  -> per point of total {gk[0]:+.4f}; at a 16-point spread: big roles on the underdog {-gk[1]:+.1%}, on the favourite {-gk[2]:+.1%}, small roles {gk[3]:+.1%}")
    game_report(M, proj, y, dev, fav, log, "after")
    score("sims + bench scale + the game's line", proj, y, log)
    h = M.avg_season.notna().to_numpy()
    avg_all = M.avg_season.to_numpy()
    log("  on games where he has a season average:")
    score("  sims + bench scale", proj[h], y[h], log)
    score("  his season average to date", M.avg_season.to_numpy()[h], y[h], log)
    score("  his last-10 average", M.avg_l10.to_numpy()[h], y[h], log)
    log("  bench scale by sim minutes: " + "  ".join(f"{k}:{v:.2f}" for k, v in zip(MIN_KNOTS, bench)))
    log("\n  by sim minutes            n     sim min  real min    proj    real    bias")
    for lo, hi in [(0, 8), (8, 14), (14, 20), (20, 26), (26, 32), (32, 48)]:
        m = ((M.min_m >= lo) & (M.min_m < hi)).to_numpy()
        log(f"  {lo:>2}-{hi:<2}               {m.sum():>7,}  {M.min_m[m].mean():>8.1f}  {M.min_act[m].mean():>8.1f}  {proj[m].mean():>6.1f}  {y[m].mean():>6.1f}  {(proj[m] - y[m]).mean():>+6.2f}")
    log("\n  by games played this season (stale roles show up early)")
    for lo, hi in [(0, 1), (1, 6), (6, 16), (16, 100)]:
        m = ((M.n_season >= lo) & (M.n_season < hi)).to_numpy()
        log(f"  games {lo:>2}-{hi:<3}         {m.sum():>7,}  minutes MAE {(M.min_m[m] - M.min_act[m]).abs().mean():.2f}   proj MAE {np.abs(proj[m] - y[m]).mean():.2f}   bias {(proj[m] - y[m]).mean():+.2f}")
    m = ((M.n_season >= 3) & (M.n_season < 15) & M.min_season.notna()).to_numpy()
    gap = (M.min_m - M.min_season).to_numpy()
    log("  sim minutes minus his season average (3-14 games in):")
    for lo, hi in [(-40, -6), (-6, -3), (-3, 3), (3, 6), (6, 40)]:
        k = m & (gap >= lo) & (gap < hi)
        if k.sum() > 30:
            log(f"    {lo:>4}..{hi:<3}  n={k.sum():>5,}   sim min {M.min_m[k].mean():5.1f}  season {M.min_season[k].mean():5.1f}  real {M.min_act[k].mean():5.1f}   proj bias {(proj[k] - y[k]).mean():+.2f}")

    log("\nSTAR OUT: team-mates' projections when a 30+ point regular sits (the biggest lever in NBA DFS)")
    so = (M.star_out > 0).to_numpy()
    rank = M.assign(p=proj).groupby(["game_id", "team"]).p.rank(ascending=False).to_numpy()
    for label, k in [("his team's top 3 that night", rank <= 3), ("the next 3", (rank > 3) & (rank <= 6)), ("the rest", rank > 6)]:
        a, b = so & k, ~so & k
        log(f"  {label:<28} star out: n={a.sum():>5,}  proj {proj[a].mean():5.1f}  real {y[a].mean():5.1f}  bias {(proj[a] - y[a]).mean():+5.2f}  MAE {np.abs(proj[a] - y[a]).mean():.2f}"
            f"   |   full strength: proj {proj[b].mean():5.1f}  real {y[b].mean():5.1f}  bias {(proj[b] - y[b]).mean():+5.2f}  MAE {np.abs(proj[b] - y[b]).mean():.2f}")
    k = so & h
    if k.sum() > 100:
        log("  in those star-out games:")
        score("  sims + bench scale", proj[k], y[k], log)
        score("  his season average to date", avg_all[k], y[k], log)

    # an optimizer hunts for players projected well above their price, and the price follows the
    # season average: when the projection says "much more than usual", how much of that shows up?
    avg = M.avg_season.to_numpy()
    m = (M.n_season >= 5).to_numpy() & h
    gap = proj - avg
    log("\nVALUE PICKS: projection minus his season average (5+ games in) - the players an optimizer goes looking for")
    for lo, hi in [(-60, -6), (-6, -3), (-3, 3), (3, 6), (6, 10), (10, 60)]:
        k = m & (gap >= lo) & (gap < hi)
        if k.sum() > 30:
            came = (y[k].mean() - avg[k].mean()) / (proj[k].mean() - avg[k].mean()) if abs(proj[k].mean() - avg[k].mean()) > 1 else float("nan")
            log(f"    {lo:>4}..{hi:<3} n={k.sum():>6,}   proj {proj[k].mean():5.1f}   season avg {avg[k].mean():5.1f}   real {y[k].mean():5.1f}   "
                f"bias {(proj[k] - y[k]).mean():+5.2f}   share of the gap that showed up {came:.0%}")
    avg_w = {}
    for label, k in [("all", m), ("under 20 sim minutes", m & (M.min_m < 20).to_numpy()), ("20+ sim minutes", m & (M.min_m >= 20).to_numpy())]:
        A = np.c_[proj[k], avg[k], np.ones(k.sum())]
        c = np.linalg.lstsq(A, y[k], rcond=None)[0]
        log(f"  best straight mix, {label}: real = {c[0]:.2f} x projection + {c[1]:.2f} x season average {c[2]:+.2f}   "
            f"(MAE {np.abs(A @ c - y[k]).mean():.2f} vs {np.abs(proj[k] - y[k]).mean():.2f} projection alone)")
        avg_w[label] = round(float(max(c[1], 0.0) / max(c[0] + max(c[1], 0.0), 1e-9)), 3)

    # ---------------------------------------------------------------- the spread
    log("\nRANGES: how often the real score lands inside the sims' ranges (honest = 50% / 80% / 10% / 10% / 2.5%)")
    Xb = X * fb[:, None].astype(np.float32)
    big = proj >= 8
    rng = np.random.default_rng(5)
    z = rng.standard_normal(X.shape).astype(np.float32)
    best_sd, best_err = 0.0, 9.9
    grid = [old.get("role_sd", PJ.ROLE_SD)] if args.check and old else [0.0, 0.06, 0.10, 0.14, 0.18, 0.22, 0.26, 0.30]
    for sd in grid:
        Xs = Xb * np.exp(sd * z - sd * sd / 2)
        in80, hi = spread_report(Xs[big], y[big], proj[big], log, f"swing sd {sd:.2f}")
        err = abs(in80 - 0.8) + abs(hi - 0.1)
        if err < best_err:
            best_sd, best_err = sd, err
    log(f"  -> swing sd {best_sd:.2f}")
    Xs = Xb * np.exp(best_sd * z - best_sd * best_sd / 2)
    log("  by projection size, at that swing:")
    for lo, hi in [(8, 15), (15, 25), (25, 35), (35, 80)]:
        k = (proj >= lo) & (proj < hi)
        spread_report(Xs[k], y[k], proj[k], log, f"  proj {lo}-{hi}")
    # lineups are sums of players: do players in the same game move together as much as the sims say?
    # (too narrow here = the sims understate how a team's or a game's players rise and fall together)
    log("  added up (a lineup stacks players from one team or game):")
    for label, keys in [("a team's players", ["game_id", "team"]), ("a game's players", ["game_id"]),
                        ("a team's top 3", ["game_id", "team"])]:
        tot, yy = [], []
        for i in M.groupby(keys, sort=False).indices.values():
            if label.endswith("top 3"):
                i = i[np.argsort(-proj[i])[:3]]
            tot.append(Xs[i].sum(axis=0))
            yy.append(y[i].sum())
        spread_report(np.stack(tot), np.array(yy), None, log, "  " + label)
    del z, Xs

    # ---------------------------------------------------------------- the market
    mk = market_table(args.season, M, S)
    fixed = args.check and bool(old)
    mkt_w, rest_w, shade = old.get("mkt_w", 0.8), old.get("rest_w", 0.0), old.get("mkt_shade", 1.0)
    nl_proj, nl_scale = old.get("noline_proj", NOLINE_KNOTS), old.get("noline_scale", [1.0] * len(NOLINE_KNOTS))
    if mk:
        idx = np.array(sorted(mk))
        own = {ri: {c: np.asarray(S[ri][:, k], dtype=np.int64) for k, c in enumerate(PJ.STATS)} for ri in idx}
        rawf = {ri: PJ.market_raw(own[ri], mk[ri]) for ri in idx}
        log(f"\nMARKET: {len(idx):,} player-games with stored prop lines ({M.game_id[idx].nunique()} games)")
        score("sims + bench scale (no market)", proj[idx], y[idx], log)

        def with_market(w, rw, sh):
            PJ.MKT_W.update({"pts": w, "reb": w, "ast": w})
            PJ.REST_W, PJ.MKT_SHADE = rw, sh
            out = np.empty(len(idx))
            for n_, ri in enumerate(idx):
                f = PJ.blend_factors(own[ri], rawf[ri], fb[ri])
                fv = np.array([f[c] for c in PJ.STATS], dtype=np.float32)
                out[n_] = PJ.dk_points(np.asarray(S[ri], dtype=np.float32) * fv).mean()
            return out
        if fixed:
            score(f"{mkt_w:.0%} of the way to the lines, shaded x{shade}", with_market(mkt_w, rest_w, shade), y[idx], log)
        else:
            res = {}
            for sh in (1.0, 0.98, 0.96, 0.94):
                for w in (0.6, 0.8, 1.0):
                    res[(w, sh)] = score(f"{w:.0%} of the way to the lines, shaded x{sh}", with_market(w, 0.0, sh), y[idx], log)
            # of the settings within 0.01 of the best, the one that leans on the lines least: live lines can
            # be stale (posted before the news), and the sims are the only other opinion
            best_mae = min(res.values())
            mkt_w, shade = min((k for k in res if res[k] <= best_mae + 0.01), key=lambda k: (k[0], res[k]))
            res2 = {rw: score(f"  ... other stats follow {rw:.0%}", with_market(mkt_w, rw, shade), y[idx], log) for rw in (0.0, 0.5)}
            rest_w = min(res2, key=res2.get)
        log(f"  -> market weight {mkt_w}, shade {shade}, other stats follow {rest_w}")
        # players the books left unpriced, in the same games
        gset = set(M.game_id[idx])
        nl = np.array([i for i in np.nonzero(M.game_id.isin(gset).to_numpy())[0] if i not in mk])
        log(f"\nNO LINE: {len(nl):,} player-games the books did not price, in those games")
        score("sims + bench scale", proj[nl], y[nl], log)
        for lo, hi in [(0, 8), (8, 14), (14, 20), (20, 30), (30, 80)]:
            k = nl[(proj[nl] >= lo) & (proj[nl] < hi)]
            if len(k) > 30:
                log(f"    proj {lo:>2}-{hi:<2}  n={len(k):>5,}   proj {proj[k].mean():5.1f}   real {y[k].mean():5.1f}   bias {(proj[k] - y[k]).mean():+.2f}")
        if not fixed:
            # one number: what unpriced players projected 14+ really score per projected point (the shape
            # above that did not repeat from 2025-26 to 2024-25 on ~100 player-games a bucket; the level did)
            k = nl[proj[nl] >= 14]
            r = float(y[k].sum() / max(proj[k].sum(), 1e-9)) if len(k) >= 50 else 1.0
            nl_proj, nl_scale = NOLINE_KNOTS, [1.0, round(min(max(r, 0.8), 1.0), 4)]
        adj = proj[nl] * np.interp(proj[nl], nl_proj, nl_scale)
        score("with the no-line scale " + " ".join(f"{a}:{b:.2f}" for a, b in zip(nl_proj, nl_scale)), adj, y[nl], log)
    if not args.check:
        CALIB.write_text(json.dumps({"season": args.season, "sims": int(S.shape[1]), "min_knots": MIN_KNOTS, "bench": bench,
                                     "total_k": gk[0], "dog_k": gk[1], "fav_k": gk[2], "bench_k": gk[3],
                                     "role_sd": best_sd, "mkt_w": mkt_w, "mkt_shade": shade, "rest_w": rest_w,
                                     "noline_proj": nl_proj, "noline_scale": nl_scale, "avg_w": avg_w,
                                     "min_prev_w": PJ.MIN_PREV_W}, indent=1))
        log(f"\ncalib.json written ({CALIB})")
    (data.CACHE / f"dfs_bt_{args.season}{'_check' if args.check else ''}.log").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
