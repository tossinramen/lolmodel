"""Game-level margin model: opponent-adjusted EPA ratings + QB + rest -> home margin.

The snap-by-snap engine is good at distributions (player ranges, score
spreads) but its team strength is built bottom-up and comes out noisy. This
model goes straight at the number the spread is about. Every week it:

  1. rates each team's offence and defence from its earlier games - EPA per
     play, passing and rushing separately, with plays in decided games
     (win probability outside 10-90%) left out - by a recency-weighted ridge
     regression that adjusts for who each team played (and home field);
  2. rates teams on points the same way (a weighted SRS);
  3. rates the starting QB on his own career EPA per dropback, and charges
     the difference between this week's starter and the QBs the team's
     rating was built on (injuries, benchings, trades);
  4. turns those differences plus rest into a projected home margin with a
     linear model fit only on earlier games.

    python -m nflsim.margin            # walk-forward evaluation, 2021 on

Nothing a week sees comes from that week or later.
"""
import sys
import time

import numpy as np
import pandas as pd

from .margin_data import load_epa, load_schedule

# Rating settings (picked on 2019-2022 walk-forward, then frozen).
HALF_LIFE = 10.0        # weeks: how fast old games fade
CARRY = 0.55            # weight on last season's games relative to a same-age current one
RIDGE = 6.0             # pull toward average, in "games" of evidence
QB_K = 250.0            # dropbacks of evidence before a QB's own EPA counts fully
QB_DECAY = 0.985        # per dropback-game, career QB rating fade
PLAYS_PER_GAME = 62.0
DROPBACKS = 36.0
FEATURES = ["f_pass", "f_rush", "f_pts", "f_qb", "f_rest", "hfa"]
# The projection the picks use: the model's margin pulled 40% toward a
# pick'em. Chosen on 2019-24 (ATS vs closing lines: 1.0 -> 49.9%, 0.8 -> 51.0%,
# 0.6 -> 51.5%, 0.4 -> 51.4%); held out, 2025 went 52.5% and 2026 wks 1-6 60.9%.
# It leans to underdogs, which cover a little over half the time long-run.
SHRINK = 0.6
SD_MARGIN = 13.5        # spread of real margins around a projection (for win odds)


# ------------------------------------------------------------------ team games
def team_games(epa, sched):
    """One row per team per game: offensive EPA/play (pass, rush), points, starter QB."""
    p = epa[epa.play_type.isin(["pass", "run"]) & epa.epa.notna() & (epa.qb_kneel != 1) & (epa.qb_spike != 1)]
    live = p[p.wp.between(0.10, 0.90)]
    drop = live.qb_dropback == 1
    g = live.assign(pass_epa=np.where(drop, live.epa, np.nan), rush_epa=np.where(~drop, live.epa, np.nan))
    off = g.groupby(["game_id", "posteam"]).agg(
        pass_epa=("pass_epa", "mean"), rush_epa=("rush_epa", "mean"),
        n_pass=("pass_epa", "count"), n_rush=("rush_epa", "count")).reset_index()
    # starter = most dropbacks; his EPA per dropback over the whole game (all plays)
    qb = p[(p.qb_dropback == 1) & p.passer_player_id.notna()]
    qbg = qb.groupby(["game_id", "posteam", "passer_player_id"]).agg(n=("epa", "size"), e=("epa", "sum")).reset_index()
    starters = qbg.sort_values("n").groupby(["game_id", "posteam"]).tail(1)
    off = off.merge(starters.rename(columns={"posteam": "posteam", "passer_player_id": "qb", "n": "qb_n", "e": "qb_e"}),
                    on=["game_id", "posteam"], how="left")
    s = sched[sched.game_id.isin(off.game_id.unique())]
    rows = []
    for r in s.itertuples():
        for team, opp, home, pf, pa in ((r.home_team, r.away_team, 1, r.home_score, r.away_score),
                                         (r.away_team, r.home_team, 0, r.away_score, r.home_score)):
            rows.append((r.game_id, r.season, r.week, r.gameday, team, opp, home, r.location == "Neutral", pf, pa))
    tg = pd.DataFrame(rows, columns=["game_id", "season", "week", "gameday", "team", "opp", "home", "neutral", "pf", "pa"])
    tg = tg.merge(off.rename(columns={"posteam": "team"}), on=["game_id", "team"], how="left")
    return tg.sort_values(["gameday", "game_id", "home"]).reset_index(drop=True)


# ------------------------------------------------------------------ ratings
def _weights(prior, season, week_index):
    ago = week_index - prior.widx.to_numpy()
    w = 0.5 ** (np.maximum(ago, 0) / HALF_LIFE)
    return w * np.where(prior.season.to_numpy() < season, CARRY, 1.0)


def _ridge(rows_team, rows_opp, home, y, w, teams, lam):
    """y ~ mu + o[team] + d[opp] + h*home, weighted, ridge on o and d."""
    T = len(teams)
    ix = {t: i for i, t in enumerate(teams)}
    n = len(y)
    X = np.zeros((n, 2 * T + 2))
    X[np.arange(n), [ix[t] for t in rows_team]] = 1.0
    X[np.arange(n), [T + ix[t] for t in rows_opp]] = 1.0
    X[:, 2 * T] = home
    X[:, 2 * T + 1] = 1.0
    sw = np.sqrt(w)
    A = X * sw[:, None]
    b = y * sw
    reg = np.full(2 * T + 2, lam)
    reg[2 * T:] = 1e-6
    coef = np.linalg.solve(A.T @ A + np.diag(reg), A.T @ b)
    return {t: coef[ix[t]] for t in teams}, {t: coef[T + ix[t]] for t in teams}, coef[2 * T], coef[2 * T + 1]


def qb_ratings(tg):
    """Career EPA per dropback for every QB, as of each game (only earlier games), shrunk."""
    league = (tg.qb_e.sum() / tg.qb_n.sum())
    rating = {}          # qb -> (eff_n, eff_sum)
    out = np.full(len(tg), np.nan)
    order = tg.sort_values(["gameday", "game_id"]).index
    last_day = None
    pending = []
    for i in order:
        r = tg.loc[i]
        if r.gameday != last_day:       # apply everything from earlier days first
            for q, n, e in pending:
                cn, ce = rating.get(q, (0.0, 0.0))
                rating[q] = (cn * QB_DECAY + n, ce * QB_DECAY + e)
            pending = []
            last_day = r.gameday
        q = r.qb
        if isinstance(q, str):
            cn, ce = rating.get(q, (0.0, 0.0))
            out[i] = (ce + QB_K * (league - 0.05)) / (cn + QB_K)   # unknown QBs start a bit below average
            pending.append((q, r.qb_n, r.qb_e))
    return out, rating, league


def build_features(tg, sched, upcoming_qb=None):
    """Rows for every game (played and scheduled), features from earlier games only."""
    tg = tg.copy()
    weeks = sorted(set(zip(sched.season, sched.week)))
    widx = {sw: i for i, sw in enumerate(weeks)}
    tg["widx"] = [widx[(s, w)] for s, w in zip(tg.season, tg.week)]
    tg["qb_rating"], qb_state, league = qb_ratings(tg)
    played = tg[tg.pf.notna() & tg.pass_epa.notna()]
    teams = sorted(set(tg.team))
    feats = []
    games = sched.copy()
    games["widx"] = [widx[(s, w)] for s, w in zip(games.season, games.week)]
    for (season, week), wk in games.groupby(["season", "week"], sort=True):
        i = widx[(season, week)]
        prior = played[(played.widx < i) & (played.season >= season - 1)]
        if prior.widx.nunique() < 4:
            continue
        w = _weights(prior, season, i)
        hom = np.where(prior.neutral, 0.0, np.where(prior.home == 1, 1.0, -1.0)) * 0.5
        wp = w * prior.n_pass.to_numpy() / 35.0
        wr = w * prior.n_rush.fillna(0).to_numpy() / 25.0
        op, dp, _, _ = _ridge(prior.team, prior.opp, hom, prior.pass_epa.fillna(0).to_numpy(), wp, teams, RIDGE)
        okr = prior.rush_epa.notna().to_numpy()
        orr, drr, _, _ = _ridge(prior.team[okr], prior.opp[okr], hom[okr], prior.rush_epa[okr].to_numpy(), wr[okr], teams, RIDGE)
        pts = (prior.pf - prior.pa).to_numpy() / 2.0
        om, dm, _, _ = _ridge(prior.team, prior.opp, hom, pts, w, teams, RIDGE)
        # the QB each team's pass rating was built on: weighted average of its starters' ratings
        built = {}
        for t, gq in prior.groupby("team"):
            ww = w[prior.team.to_numpy() == t]
            qr = gq.qb_rating.to_numpy()
            ok = ~np.isnan(qr)
            built[t] = float(np.average(qr[ok], weights=ww[ok])) if ok.any() else league
        rest = lambda r_: np.clip(np.nan_to_num(r_, nan=7.0), 4, 14)
        for r in wk.itertuples():
            h, a = r.home_team, r.away_team

            def starter_rating(team, col):
                row = tg[(tg.game_id == r.game_id) & (tg.team == team)]
                if len(row) and not np.isnan(row.qb_rating.iloc[0]):
                    return float(row.qb_rating.iloc[0])
                q = getattr(r, col)
                if upcoming_qb and (r.game_id, team) in upcoming_qb:
                    q = upcoming_qb[(r.game_id, team)]
                if isinstance(q, str) and q in qb_state:
                    cn, ce = qb_state[q]
                    return (ce + QB_K * (league - 0.05)) / (cn + QB_K)
                return built.get(team, league)
            qh, qa = starter_rating(h, "home_qb_id"), starter_rating(a, "away_qb_id")
            feats.append({
                "game_id": r.game_id, "season": season, "week": week, "home": h, "away": a,
                "f_pass": (op[h] + dp[a] - op[a] - dp[h]) * 35.0,      # EPA/dropback edge x dropbacks
                "f_rush": (orr[h] + drr[a] - orr[a] - drr[h]) * 25.0,
                "f_pts": (om[h] + dm[a] - om[a] - dm[h]),
                "f_qb": ((qh - built.get(h, league)) - (qa - built.get(a, league))) * DROPBACKS,
                "f_rest": float(rest(r.home_rest) - rest(r.away_rest)),
                "hfa": 0.0 if r.location == "Neutral" else 1.0,
            })
    return pd.DataFrame(feats)


# ------------------------------------------------------------------ fitting
def fit_linear(X, y, lam=1.0):
    A = np.c_[X, np.ones(len(X))]
    reg = np.full(A.shape[1], lam)
    reg[-1] = 1e-6
    return np.linalg.solve(A.T @ A + np.diag(reg), A.T @ y)


def predict_linear(coef, X):
    return np.c_[X, np.ones(len(X))] @ coef


def walk_forward(F, games, first=(2021, 1), feats=FEATURES):
    """Refit the margin model before every week on all earlier games; predict that week."""
    D = F.merge(games[["game_id", "result", "spread_line", "home_moneyline", "away_moneyline", "game_type"]], on="game_id")
    D = D.sort_values(["season", "week"]).reset_index(drop=True)
    preds = np.full(len(D), np.nan)
    keys = list(dict.fromkeys(zip(D.season, D.week)))
    for s, w in keys:
        if (s, w) < first:
            continue
        test = (D.season == s) & (D.week == w)
        train = D[((D.season < s) | ((D.season == s) & (D.week < w))) & D.result.notna()]
        if len(train) < 200:
            continue
        coef = fit_linear(train[feats].to_numpy(), train.result.to_numpy())
        preds[test.to_numpy()] = predict_linear(coef, D.loc[test, feats].to_numpy())
    D["pred"] = preds
    return D


def ats(D, col="pred", min_edge=0.0):
    d = D[D[col].notna() & D.result.notna() & D.spread_line.notna()]
    edge = d[col] - d.spread_line
    d = d[edge.abs() >= min_edge]
    edge = d[col] - d.spread_line
    pick_home = edge > 0
    cover = d.result - d.spread_line
    win = np.where(pick_home, cover > 0, cover < 0)
    push = cover == 0
    w, l = int((win & ~push).sum()), int((~win & ~push).sum())
    return w, l, int(push.sum())


def report(D, label):
    out = []
    for s in sorted(D.season.unique()):
        d = D[(D.season == s) & D.pred.notna() & D.result.notna()]
        if d.empty:
            continue
        w, l, p = ats(d)
        mae = (d.pred - d.result).abs().mean()
        mmae = (d.spread_line - d.result).abs().mean()
        out.append(f"  {s}: ATS {w}-{l}-{p} ({w / max(w + l, 1):.1%})  MAE {mae:.2f} (market {mmae:.2f})  corr {np.corrcoef(d.pred, d.result)[0, 1]:.3f} (mkt {np.corrcoef(d.spread_line, d.result)[0, 1]:.3f})")
    d = D[D.pred.notna() & D.result.notna()]
    w, l, p = ats(d)
    print(f"{label}: ATS {w}-{l}-{p} ({w / max(w + l, 1):.1%}), MAE {(d.pred - d.result).abs().mean():.2f} vs market {(d.spread_line - d.result).abs().mean():.2f}")
    print("\n".join(out))


def projections(upcoming_qb=None, refresh=True):
    """Walk-forward projected home margins for every game since 2019 week 6,
    plus the coming games: each from a model fit only on earlier games.
    Returns a frame keyed by game_id with `pred` (raw) and `proj` (shrunk)."""
    epa = load_epa(refresh_current=refresh)
    sched = load_schedule()
    sched = sched[sched.season >= 2018]
    tg = team_games(epa, sched)
    F = build_features(tg, sched, upcoming_qb)
    D = walk_forward(F, sched, first=(2019, 6))
    D["proj"] = SHRINK * D.pred
    return D[["game_id", "season", "week", "home", "away", "pred", "proj", "result", "spread_line",
              "home_moneyline", "away_moneyline"]]


def spread_pick(home, away, proj, spread):
    """The side of the market spread the projection favours. nflverse spread:
    + = home favoured by that much, so the home team covers when margin > spread."""
    if proj is None or spread is None or proj != proj or spread != spread or proj == spread:
        return None
    if proj > spread:
        team, line = home, -spread
    else:
        team, line = away, spread
    return {"team": team, "side": "home" if team == home else "away", "line": float(line),
            "label": f"{team} {'PK' if line == 0 else f'{line:+g}'}", "edge": round(abs(proj - spread), 1)}


def ml_lean(pick, ml_home, ml_away):
    """Moneyline only as a lean, on the spread pick when it is a small dog (+0.5 to +3):
    the one ML rule near break-even on 2019-24 (-1.4%); every other lost 4-15%."""
    if not pick or not (0.5 <= pick["line"] <= 3.0):
        return None
    odds = ml_home if pick["side"] == "home" else ml_away
    if odds is None or odds != odds:
        return None
    return {"team": pick["team"], "side": pick["side"], "odds": float(odds), "label": f"{pick['team']} ML"}


def grade_spread(pick, margin, spread):
    if not pick or margin is None or margin != margin:
        return None
    cov = margin - spread
    if cov == 0:
        return "P"
    return "W" if (cov > 0) == (pick["side"] == "home") else "L"


def grade_ml(lean, margin):
    if not lean or margin is None or margin != margin:
        return None, 0.0
    if margin == 0:
        return "P", 0.0
    won = (margin > 0) == (lean["side"] == "home")
    o = lean["odds"]
    return ("W", (o / 100 if o > 0 else 100 / -o)) if won else ("L", -1.0)


def long_run(D):
    """The spread rule and the ML lean, season by season, at closing lines."""
    out = []
    for season, d in D[D.result.notna() & D.spread_line.notna() & D.proj.notna()].groupby("season"):
        sp = {"W": 0, "L": 0, "P": 0}
        ml = {"W": 0, "L": 0, "P": 0, "units": 0.0}
        for r in d.itertuples():
            p = spread_pick(r.home, r.away, r.proj, r.spread_line)
            res = grade_spread(p, r.result, r.spread_line)
            if res:
                sp[res] += 1
            lean = ml_lean(p, r.home_moneyline, r.away_moneyline)
            mres, units = grade_ml(lean, r.result)
            if mres:
                ml[mres] += 1
                ml["units"] = round(ml["units"] + units, 2)
        out.append({"season": int(season), "spread": sp, "ml": ml})
    return out


def main():
    sys.stdout.reconfigure(errors="replace")
    t0 = time.time()
    epa = load_epa(refresh_current=False)
    sched = load_schedule()
    sched = sched[sched.season >= 2018]
    tg = team_games(epa, sched)
    F = build_features(tg, sched)
    print(f"features for {len(F)} games in {time.time() - t0:.0f}s")
    D = walk_forward(F, sched)
    report(D, "margin model")


if __name__ == "__main__":
    main()
