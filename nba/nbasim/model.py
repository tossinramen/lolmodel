"""Game-level spread model: who plays, how good they are, and the schedule.

Every refit (weekly through a season) it:

  1. rates every player by ridge regression on game margins per 100
     possessions: each game is one row, a player's share of his team's
     minutes counts for (home) or against (away) the margin, plus home court.
     Ratings are pulled toward a box-score prior (per-minute scoring,
     playmaking, rebounding, defence stats -> rating, itself refit), so a
     player with few minutes is rated by what he does, not by noise;
  2. rates teams the same way on whole-team indicators (what the players
     don't explain: coaching, scheme, fit);
  3. projects each game from the players available (those who played - the
     inactive list is out before tip) and their minutes as of before the
     game, plus rest (back-to-backs) and home court;
  4. maps those to a projected home margin with a linear model fit only on
     earlier games.

    python -m nbasim.model           # walk-forward evaluation vs closing lines
"""
import sys
import time

import numpy as np
import pandas as pd
from scipy import sparse

from . import data

HALF_LIFE = 180.0       # days for a game's weight to halve
CARRY = 0.8             # extra weight factor per season back
LAM_PLAYER = 25.0      # ridge strength (in game-equivalents) toward the box-score prior
LAM_TEAM = 25.0
MIN_HL = 10.0           # games: half-life of the minutes projection
REFIT_DAYS = 7
FEATURES = ["f_player", "f_team", "f_rest", "hfa"]


# ------------------------------------------------------------------ tables
def build_games(P, T, L):
    """One row per game: teams, margin, possessions, closing line, rest."""
    T = T.copy()
    T["POSS"] = T.FGA - T.OREB + T.TOV + 0.44 * T.FTA
    h = T[T.HOME == 1]
    a = T[T.HOME == 0]
    g = h.merge(a, on="GAME_ID", suffixes=("_h", "_a"))
    G = pd.DataFrame({
        "game_id": g.GAME_ID, "date": g.GAME_DATE_h, "season": g.SEASON_h, "season_type": g.SEASON_TYPE_h,
        "home": g.TEAM_ABBREVIATION_h, "away": g.TEAM_ABBREVIATION_a,
        "home_pts": g.PTS_h, "away_pts": g.PTS_a, "poss": (g.POSS_h + g.POSS_a) / 2,
    })
    G["margin"] = G.home_pts - G.away_pts
    G["net100"] = 100 * G.margin / G.poss
    G = G.merge(L[["date", "home", "away", "home_line", "home_line_open", "total", "ml_home", "ml_away", "neutral"]],
                on=["date", "home", "away"], how="left")
    G["neutral"] = G.neutral.fillna(False).astype(bool)
    G = G.sort_values(["date", "game_id"]).reset_index(drop=True)
    # days of rest (capped): from each team's previous game
    last = {}
    rh, ra = [], []
    for r in G.itertuples():
        d = pd.Timestamp(r.date)
        for team, out in ((r.home, rh), (r.away, ra)):
            prev = last.get(team)
            out.append(min((d - prev).days - 1, 4) if prev is not None else 3)
            last[team] = d
    G["rest_h"], G["rest_a"] = rh, ra
    return G


def player_games(P):
    p = P[P.MIN > 0].copy()
    tot = p.groupby(["GAME_ID", "TEAM_ABBREVIATION"]).MIN.transform("sum")
    p["share"] = 5 * p.MIN / tot                     # five floor spots: shares sum to 5 per team
    return p


# ------------------------------------------------------------------ box prior
BOX = ["PTS", "AST", "OREB", "DREB", "STL", "BLK", "TOV", "FGA", "FTA", "FG3A", "PF"]


BOX_K = 300.0           # weighted minutes of league-average play a player's per-36 rates start from


def box_rates(pg, w):
    """Per-36 box rates per player from weighted player-games, pulled toward
    league average until a player has a few hundred minutes (a 40-minute
    sample would otherwise rank a garbage-time scorer first)."""
    x = pg.assign(w=w)
    mins = (x.MIN * x.w).groupby(x.PLAYER_ID).sum()
    lg_min = float((x.MIN * x.w).sum())
    R = pd.DataFrame({c: 36 * ((x[c] * x.w).groupby(x.PLAYER_ID).sum() + BOX_K * float((x[c] * x.w).sum()) / lg_min)
                      / (mins + BOX_K) for c in BOX})
    R["mins"] = mins
    return R


# ------------------------------------------------------------------ ridge fits
PM_WEIGHT = 0.15         # weight of player plus-minus rows relative to game rows (tuned)
PM_MIN = 6.0             # minutes a player needs in a game for his plus-minus row


class Prep:
    """Every game's regression rows, built once and sliced by date for each refit:
    game rows (minutes shares, + home / - away, y = net points per 100) and
    plus-minus rows (a player's own rating counts fully, teammates by their
    share of the other four spots, opponents by their share of five;
    y = his on-court net per 100)."""

    def __init__(self, G, pg):
        self.G = G.reset_index(drop=True)
        self.players = np.array(sorted(pg.PLAYER_ID.unique()))
        pi = {p: j for j, p in enumerate(self.players)}
        gi = {g: i for i, g in enumerate(self.G.game_id)}
        sub = pg[pg.GAME_ID.isin(gi)]
        home_of = dict(zip(self.G.game_id, self.G.home))
        sign = np.where(sub.TEAM_ABBREVIATION.to_numpy() == sub.GAME_ID.map(home_of).to_numpy(), 1.0, -1.0)
        self.Xg = sparse.csr_matrix((sign * sub.share.to_numpy(), (sub.GAME_ID.map(gi).to_numpy(),
                                     sub.PLAYER_ID.map(pi).to_numpy())), shape=(len(gi), len(pi)))
        self.box = sub[["GAME_ID", "PLAYER_ID", "MIN"] + BOX].assign(gidx=sub.GAME_ID.map(gi).to_numpy(),
                                                                     pidx=sub.PLAYER_ID.map(pi).to_numpy())
        # plus-minus rows, vectorised: every qualifying player-game paired with
        # everyone in that game (himself 1, teammates 4 x their share of the
        # other minutes, opponents -5 x their share)
        df = pd.DataFrame({"g": sub.GAME_ID.map(gi).to_numpy(), "team": sub.TEAM_ABBREVIATION.to_numpy(),
                           "p": sub.PLAYER_ID.map(pi).to_numpy(), "m": sub.MIN.to_numpy(float),
                           "pm": sub.PLUS_MINUS.to_numpy(float)})
        df["tot"] = df.groupby(["g", "team"]).m.transform("sum")
        gtot = df.groupby("g").m.transform("sum")
        df["otot"] = gtot - df.tot
        poss = self.G.poss.to_numpy()
        neutral = self.G.neutral.to_numpy()
        home = self.G.home.to_numpy()
        me = df[(df.m >= PM_MIN) & df.pm.notna() & (df.otot > 0)].reset_index(drop=True)
        me = me[np.isfinite(poss[me.g.to_numpy()]) & (poss[me.g.to_numpy()] > 0)].reset_index(drop=True)
        me["r"] = np.arange(len(me))
        pairs = me[["r", "g", "team", "p", "m", "tot", "otot"]].merge(
            df[["g", "team", "p", "m"]].rename(columns={"team": "t2", "p": "p2", "m": "m2"}), on="g")
        same = (pairs.t2 == pairs.team).to_numpy()
        val = np.where(pairs.p2 == pairs.p, 1.0,
                       np.where(same, 4 * pairs.m2 / np.maximum(pairs.tot - pairs.m, 1e-9), -5 * pairs.m2 / pairs.otot))
        self.Xp = sparse.csr_matrix((val, (pairs.r.to_numpy(), pairs.p2.to_numpy())), shape=(len(me), len(pi)))
        gg = me.g.to_numpy()
        self.yp = (100 * me.pm / np.maximum(poss[gg] * me.m / 48, 1.0)).to_numpy()
        self.fp = (me.m / 48).to_numpy()
        self.hp = np.where(neutral[gg], 0.0, np.where(me.team.to_numpy() == home[gg], 1.0, -1.0))
        self.gp = gg


_PREPS = {}


def prep_for(G, pg):
    """The Prep for these tables: in memory, else from disk if the games haven't changed, else built (~4 min)."""
    import pickle
    key = (id(G), id(pg))
    if key not in _PREPS:
        _PREPS.clear()
        sig = (len(G), str(G.date.max()), len(pg), int(G.margin.notna().sum()))
        path = data.CACHE / "prep.pkl"
        prep = None
        if path.exists():
            try:
                saved_sig, prep = pickle.loads(path.read_bytes())
                prep = prep if saved_sig == sig else None
            except Exception:
                prep = None
        if prep is None:
            prep = Prep(G, pg)
            path.write_bytes(pickle.dumps((sig, prep)))
        _PREPS[key] = prep
    return _PREPS[key]


def fit_ratings(G, pg, asof, prep=None):
    """Player ratings (net points per 100 possessions on the floor, relative to average),
    team residual ratings and home court, from games before `asof`."""
    prep = prep or prep_for(G, pg)
    GG = prep.G
    dates = pd.to_datetime(GG.date)
    ok = ((GG.date < asof) & GG.net100.notna() & (dates >= pd.Timestamp(asof) - pd.Timedelta(days=3 * 365))).to_numpy()
    idx = np.flatnonzero(ok)
    past = GG.iloc[idx]
    days = (pd.Timestamp(asof) - dates.iloc[idx]).dt.days.to_numpy()
    # a season started in October: a game in Jan 2026 belongs to 2025-26
    cur_start = int(asof[:4]) if int(asof[5:7]) >= 8 else int(asof[:4]) - 1
    seasons_back = cur_start - past.season.str[:4].astype(int).to_numpy()
    w = 0.5 ** (days / HALF_LIFE) * CARRY ** seasons_back
    wg = np.zeros(len(GG))
    wg[idx] = w
    X = prep.Xg[idx]
    hfa = np.where(past.neutral.to_numpy(), 0.0, 1.0)
    y = past.net100.to_numpy()
    if PM_WEIGHT > 0:
        sel = ok[prep.gp]
        Xall = sparse.vstack([X, prep.Xp[sel]]).tocsr()
        yall = np.r_[y, prep.yp[sel]]
        wall = np.r_[w, wg[prep.gp[sel]] * PM_WEIGHT * prep.fp[sel]]
        hall = np.r_[hfa, prep.hp[sel]]
    else:
        Xall, yall, wall, hall = X, y, w, hfa
    # only players who appear in the window
    cols = np.unique(Xall.indices)
    Xall = Xall[:, cols]
    X = X[:, cols]
    players = prep.players[cols]
    bx = prep.box[ok[prep.box.gidx.to_numpy()]]
    R = box_rates(bx, wg[bx.gidx.to_numpy()]).reindex(players)
    R = R.fillna(R.mean())
    Z = np.c_[R[BOX].to_numpy(), np.ones(len(players))]
    prior = np.zeros(len(players))
    sw = np.sqrt(wall)
    A = sparse.hstack([Xall, sparse.csr_matrix(hall[:, None])]).tocsr()
    Aw = sparse.diags(sw) @ A
    M = (Aw.T @ Aw).toarray() + np.diag(np.r_[np.full(len(players), LAM_PLAYER), 1e-6])
    for _ in range(2):
        # ridge toward prior: beta = prior + delta
        resid = yall - Xall @ prior
        sol = np.linalg.solve(M, Aw.T @ (resid * sw))
        beta = prior + sol[:-1]
        h = sol[-1]
        # refit the prior: regress beta on box rates, weighted by minutes
        mw = np.sqrt(R.mins.fillna(0).to_numpy() + 1.0)
        coef, *_ = np.linalg.lstsq(Z * mw[:, None], beta * mw, rcond=None)
        prior = Z @ coef
    ratings = pd.Series(beta, index=players)
    prior_s = pd.Series(prior, index=players)
    # team residual ratings: what players don't explain (game rows only)
    res = y - X @ beta - h * hfa
    teams = sorted(set(past.home) | set(past.away))
    ti = {t: i for i, t in enumerate(teams)}
    TX = np.zeros((len(past), len(teams)))
    TX[np.arange(len(past)), past.home.map(ti)] = 1.0
    TX[np.arange(len(past)), past.away.map(ti)] = -1.0
    swg = np.sqrt(w)
    TA = TX * swg[:, None]
    tcoef = np.linalg.solve(TA.T @ TA + LAM_TEAM * np.eye(len(teams)), TA.T @ (res * swg))
    team = pd.Series(tcoef, index=teams)
    pace = {}
    for t in teams:
        m = ((past.home == t) | (past.away == t)).to_numpy()
        pace[t] = float(np.average(past.poss[m], weights=w[m])) if m.any() else float(past.poss.mean())
    return {"player": ratings, "prior": prior_s, "box_coef": dict(zip(BOX + ["const"], coef)), "team": team,
            "hfa": float(h), "pace": pace, "league_pace": float(np.average(past.poss, weights=w)), "asof": asof}


# ------------------------------------------------------------------ projected minutes
class MinutesBook:
    """Each player's minutes history, for 'recency-weighted minutes before date d' lookups."""

    def __init__(self, pg):
        self.h = {}
        for pid, gp in pg.sort_values("GAME_DATE").groupby("PLAYER_ID"):
            self.h[pid] = (gp.GAME_DATE.to_numpy(), gp.MIN.to_numpy(dtype=float))

    def asof(self, pid, d, n=25):
        if pid not in self.h:
            return None
        dates, mins = self.h[pid]
        k = np.searchsorted(dates, d, side="left")
        if k == 0:
            return None
        m = mins[max(0, k - n):k]
        w = 0.5 ** (np.arange(len(m))[::-1] / MIN_HL)
        return float(np.average(m, weights=w))


def minutes_asof(book, asof, players):
    return {p: v for p in players if (v := book.asof(p, asof)) is not None}


def team_strength(fit, roster_minutes):
    """Net rating contribution of a lineup: sum of share x rating, shares from projected minutes."""
    tot = sum(roster_minutes.values()) or 1.0
    s = 0.0
    for pid, m in roster_minutes.items():
        r = fit["player"].get(pid)
        if r is None:
            r = min(fit["prior"].median(), 0.0) - 1.0         # unknown: a bit below a typical player
        s += 5 * m / tot * r
    return s


# ------------------------------------------------------------------ features + walk-forward
def build_features(G, pg, first="2021-10-01"):
    """Features for every game from `first` on, refitting ratings every REFIT_DAYS."""
    rows = []
    dates = sorted(G[G.date >= first].date.unique())
    fit = None
    fit_day = None
    book = MinutesBook(pg)
    prep = prep_for(G, pg)
    by_game = {k: v.PLAYER_ID.tolist() for k, v in pg.groupby(["GAME_ID", "TEAM_ABBREVIATION"])}
    for d in dates:
        if fit is None or (pd.Timestamp(d) - pd.Timestamp(fit_day)).days >= REFIT_DAYS:
            fit = fit_ratings(G, pg, d, prep)
            fit_day = d
        day = G[G.date == d]
        for r in day.itertuples():
            sides = {}
            for team in (r.home, r.away):
                avail = by_game.get((r.game_id, team), [])
                mins = minutes_asof(book, d, avail)
                # players with no history yet: a bench-sized share
                mins = {p: mins.get(p, 12.0) for p in avail}
                sides[team] = mins
            pace = (fit["pace"].get(r.home, fit["league_pace"]) + fit["pace"].get(r.away, fit["league_pace"])) / 2
            f_player = (team_strength(fit, sides[r.home]) - team_strength(fit, sides[r.away])) * pace / 100
            f_team = (fit["team"].get(r.home, 0.0) - fit["team"].get(r.away, 0.0)) * pace / 100
            rows.append({"game_id": r.game_id, "date": d, "season": r.season, "home": r.home, "away": r.away,
                         "f_player": f_player, "f_team": f_team,
                         "f_rest": float(np.clip(r.rest_h, 0, 3) - np.clip(r.rest_a, 0, 3)),
                         "b2b_h": float(r.rest_h == 0), "b2b_a": float(r.rest_a == 0),
                         "hfa": 0.0 if r.neutral else fit["hfa"] * pace / 100, "pace": pace})
    return pd.DataFrame(rows)


SHRINK = 1.0             # projection used for picks = SHRINK x model margin (walk-forward tuned)


def features_cached(G, pg, first="2021-10-01"):
    """Walk-forward features for every finished game, cached; only new game days are added."""
    path = data.CACHE / "features.parquet"
    F = pd.read_parquet(path) if path.exists() else None
    done = set(F.game_id) if F is not None else set()
    todo = G[(G.date >= first) & G.margin.notna() & ~G.game_id.isin(done)]
    if len(todo):
        Fn = build_features(G, pg, first=todo.date.min())
        Fn = Fn[Fn.game_id.isin(set(todo.game_id))]
        F = pd.concat([F, Fn], ignore_index=True) if F is not None else Fn
        F.to_parquet(path)
    return F


def expected_minutes(pg, book, team, d, roster, p_play):
    """Expected minutes for a roster on date d: recent minutes when he plays x how
    often he has been playing (last 10 team games) x his chance of playing."""
    tg = pg[(pg.TEAM_ABBREVIATION == team) & (pg.GAME_DATE < d)].GAME_ID.unique()
    last10 = set(sorted(tg)[-10:])
    played = pg[pg.GAME_ID.isin(last10) & (pg.TEAM_ABBREVIATION == team)].groupby("PLAYER_ID").size()
    out = {}
    for pid in roster:
        m = book.asof(pid, d)
        if m is None:
            m, freq = 12.0, 0.5
        else:
            freq = played.get(pid, 0) / max(len(last10), 1) if last10 else 1.0
            freq = max(freq, 0.25)
        out[pid] = m * freq * p_play.get(pid, 1.0)
    tot = sum(out.values()) or 1.0
    return {p: 240.0 * v / tot for p, v in out.items() if v > 0}


def project_games(P, T, L, games_meta, roster, p_play):
    """Projected home margins for upcoming games: {(date, home, away): {'pred', 'proj'}}."""
    G = build_games(P, T, L)
    pg = player_games(P)
    F = features_cached(G, pg)
    D = F.merge(G[["game_id", "margin"]], on="game_id")
    coef = fit_linear(D[FEATURES].to_numpy(), D.margin.to_numpy())
    book = MinutesBook(pg)
    out = {}
    fits = {}
    last_game = {}
    for r in G[G.margin.notna()].itertuples():
        last_game[r.home] = max(last_game.get(r.home, ""), r.date)
        last_game[r.away] = max(last_game.get(r.away, ""), r.date)
    for gm in games_meta:
        d, h, a = gm["date"], gm["home"], gm["away"]
        if d not in fits:
            fits[d] = fit_ratings(G, pg, d)
        fit = fits[d]
        mh = expected_minutes(pg, book, h, d, roster.get(h, []), p_play)
        ma = expected_minutes(pg, book, a, d, roster.get(a, []), p_play)
        pace = (fit["pace"].get(h, fit["league_pace"]) + fit["pace"].get(a, fit["league_pace"])) / 2
        rest = lambda t: min((pd.Timestamp(d) - pd.Timestamp(last_game[t])).days - 1, 4) if t in last_game else 3
        x = np.array([(team_strength(fit, mh) - team_strength(fit, ma)) * pace / 100,
                      (fit["team"].get(h, 0.0) - fit["team"].get(a, 0.0)) * pace / 100,
                      float(np.clip(rest(h), 0, 3) - np.clip(rest(a), 0, 3)),
                      fit["hfa"] * pace / 100])
        pred = float(np.r_[x, 1.0] @ coef)
        out[(d, h, a)] = {"pred": pred, "proj": SHRINK * pred}
    return out


def fit_linear(X, y, lam=1.0):
    A = np.c_[X, np.ones(len(X))]
    reg = np.full(A.shape[1], lam)
    reg[-1] = 1e-6
    return np.linalg.solve(A.T @ A + np.diag(reg), A.T @ y)


def walk_forward(F, G, feats=FEATURES, first="2022-10-01"):
    D = F.merge(G[["game_id", "margin", "home_line", "total", "ml_home", "ml_away", "season_type", "home_pts", "away_pts"]],
                on="game_id")
    D = D.sort_values("date").reset_index(drop=True)
    D["pred"] = np.nan
    weeks = sorted(set(pd.to_datetime(D.date).dt.to_period("W").astype(str)))
    D["wk"] = pd.to_datetime(D.date).dt.to_period("W").astype(str)
    for wk in weeks:
        test = D.wk == wk
        if D.loc[test, "date"].min() < first:
            continue
        train = D[(D.date < D.loc[test, "date"].min()) & D.margin.notna()]
        if len(train) < 300:
            continue
        coef = fit_linear(train[feats].to_numpy(), train.margin.to_numpy())
        D.loc[test, "pred"] = np.c_[D.loc[test, feats].to_numpy(), np.ones(test.sum())] @ coef
    return D


def report(D, col="pred"):
    d = D[D[col].notna() & D.margin.notna()]
    for s, x in d.groupby("season"):
        su = ((x[col] > 0) == (x.margin > 0)).mean()
        xl = x[x.home_line.notna()]
        spread = -xl.home_line                      # + = home favoured
        cov = xl.margin - spread
        pick_home = xl[col] > spread
        win = np.where(pick_home, cov > 0, cov < 0)
        push = cov == 0
        w, l = int((win & ~push).sum()), int((~win & ~push).sum())
        msu = ((spread > 0) == (xl.margin > 0)).mean()
        print(f"  {s}: winners {su:.1%} (market favourite {msu:.1%})  ATS {w}-{l} ({w / max(w + l, 1):.1%})  "
              f"MAE {(x[col] - x.margin).abs().mean():.2f} (market {(spread - xl.margin).abs().mean():.2f})  n={len(x)}")


def main():
    sys.stdout.reconfigure(errors="replace")
    t0 = time.time()
    P, T, L = data.player_logs(), data.team_logs(), data.all_lines()
    G = build_games(P, T, L)
    pg = player_games(P)
    print(f"{len(G)} games, lines on {G.home_line.notna().mean():.0%}; building features...", flush=True)
    F = build_features(G, pg)
    F.to_parquet(data.CACHE / "features.parquet")
    print(f"features in {time.time() - t0:.0f}s")
    D = walk_forward(F, G)
    D.to_parquet(data.CACHE / "walkforward.parquet")
    report(D)


if __name__ == "__main__":
    main()
