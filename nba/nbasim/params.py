"""Player and team inputs for the engine, as of any date (only earlier games)."""
import numpy as np
import pandas as pd

from .engine import P_AND1

GAME_HL = 15.0            # games: half-life of a player's rates
N_GAMES = 60              # look back this many games at most
MIN_HL = 8.0              # games: half-life of the minutes projection
MIN_PULL = (18.0, 0.92)   # recent minutes overstate the big roles: pulled toward 18 (backtest: real = 0.91 x sim + 1.6)
SHRINK = {"fg2": (0.535, 80.0), "fg3": (0.360, 120.0), "ft": (0.780, 40.0)}   # (league, attempts of prior)
COLS = ["MIN", "PTS", "FGM", "FGA", "FG3M", "FG3A", "FTM", "FTA", "OREB", "DREB", "AST", "STL", "BLK", "TOV"]
PRIOR_MIN, PRIOR_FADE = 120.0, 15
# Minutes only: weight of games from before his last long layoff (an off-season, a long injury)
# once he has played since. Cached 2024-27 games show lower minutes MAE with this decay.
PREV_SEASON_W = 0.07
LAYOFF_DAYS = 75


class PlayerBook:
    """Per-player game history for fast 'as of date d' rate lookups."""

    def __init__(self, P):
        p = P[P.MIN > 0].sort_values("GAME_DATE")
        p = p.assign(_day=pd.to_datetime(p.GAME_DATE).to_numpy().astype("datetime64[D]").astype(np.int64))
        daily = p.groupby("GAME_DATE", sort=True)[COLS].sum()
        self.league_dates = daily.index.to_numpy()
        self.league_totals = np.vstack((np.zeros(len(COLS)), daily.cumsum().to_numpy(dtype=float)))
        self.h, self.stretch = {}, {}
        for pid, g in p.groupby("PLAYER_ID"):
            self.h[pid] = (g.GAME_DATE.to_numpy(), g[COLS].to_numpy(dtype=float), g.TEAM_ABBREVIATION.to_numpy())
            self.stretch[pid] = np.r_[0, np.cumsum(np.diff(g._day.to_numpy()) > LAYOFF_DAYS)]   # games between layoffs
        self.name = dict(zip(p.PLAYER_ID, p.PLAYER_NAME))

    def rates(self, pid, d):
        """Engine inputs for player `pid` before date `d` (None if he has never played)."""
        if pid not in self.h:
            return None
        dates, X, _ = self.h[pid]
        k = np.searchsorted(dates, d, side="left")
        if k == 0:
            return None
        X = X[max(0, k - N_GAMES):k]
        age = np.arange(len(X))[::-1]
        w = 0.5 ** (age / GAME_HL)
        s = (X * w[:, None]).sum(axis=0)
        if len(X) < PRIOR_FADE:
            date_index = np.searchsorted(self.league_dates, d, side="left")
            league_total = self.league_totals[date_index]
            league_rate = league_total / max(league_total[0], 1)
            s += league_rate * PRIOR_MIN * (1 - len(X) / PRIOR_FADE)
        c = dict(zip(COLS, s))
        mins = max(c["MIN"], 1.0)
        fta_trip = max(c["FTA"] - P_AND1 * c["FGM"], 0.0) / 2
        used = c["FGA"] + c["TOV"] + fta_trip
        fg2a, fg2m = c["FGA"] - c["FG3A"], c["FGM"] - c["FG3M"]
        sh = lambda made, att, key: (made + SHRINK[key][0] * SHRINK[key][1]) / (att + SHRINK[key][1])
        wm = 0.5 ** (age / MIN_HL)
        if PREV_SEASON_W != 1.0:
            st = self.stretch[pid][k - len(X):k]
            wm = wm * np.where(st == st[-1], 1.0, PREV_SEASON_W)
        m_recent = X[:, 0]
        min_proj = float(np.average(m_recent, weights=wm))
        min_proj = MIN_PULL[0] + MIN_PULL[1] * (min_proj - MIN_PULL[0]) if min_proj > MIN_PULL[0] else min_proj
        min_sd = float(np.sqrt(np.average((m_recent - min_proj) ** 2, weights=wm))) if len(X) > 2 else 6.0
        return {
            "min": min_proj, "min_sd": min(min_sd, 9.0),
            "use": used / mins,
            "p_tov": c["TOV"] / used if used > 0 else 0.12,
            "p_ft": fta_trip / used if used > 0 else 0.1,
            "p3": c["FG3A"] / c["FGA"] if c["FGA"] > 0 else 0.3,
            "fg2": sh(fg2m, fg2a, "fg2"), "fg3": sh(c["FG3M"], c["FG3A"], "fg3"), "ft": sh(c["FTM"], c["FTA"], "ft"),
            "oreb": c["OREB"] / mins, "dreb": c["DREB"] / mins, "ast": c["AST"] / mins,
            "stl": c["STL"] / mins, "blk": c["BLK"] / mins, "games": int(len(X)),
        }


def team_inputs(T, d, team, opp, hl_days=60.0):
    """Pace and offensive-rebound chance for `team` against `opp`, from games before `d`."""
    t = T[(T.GAME_DATE < d)]
    t = t[pd.to_datetime(t.GAME_DATE) >= pd.Timestamp(d) - pd.Timedelta(days=400)]
    if t.empty:
        return {"pace": 99.0, "oreb_pct": 0.25, "ast_mult": 1.0}
    age = (pd.Timestamp(d) - pd.to_datetime(t.GAME_DATE)).dt.days.to_numpy()
    t = t.assign(w=0.5 ** (age / hl_days), POSS=t.FGA - t.OREB + t.TOV + 0.44 * t.FTA)
    opp_rows = t.set_index(["GAME_ID", "TEAM_ABBREVIATION"])

    def wavg(x, col):
        return float(np.average(x[col], weights=x.w)) if len(x) else np.nan
    me, them = t[t.TEAM_ABBREVIATION == team], t[t.TEAM_ABBREVIATION == opp]
    league_pace = wavg(t, "POSS")

    g = t[["GAME_ID", "TEAM_ABBREVIATION", "OREB", "DREB", "w", "AST", "FGM"]]
    pair = g.merge(g, on="GAME_ID", suffixes=("", "_o"))
    pair = pair[pair.TEAM_ABBREVIATION != pair.TEAM_ABBREVIATION_o]
    pair["oreb_pct"] = pair.OREB / (pair.OREB + pair.DREB_o)
    league_oreb = float(np.average(pair.oreb_pct, weights=pair.w))
    off = pair[pair.TEAM_ABBREVIATION == team]
    de = pair[pair.TEAM_ABBREVIATION_o == opp]          
    o_rate = float(np.average(off.oreb_pct, weights=off.w)) if len(off) else league_oreb
    d_rate = float(np.average(de.oreb_pct, weights=de.w)) if len(de) else league_oreb
    league_ast = float((pair.AST * pair.w).sum() / (pair.FGM * pair.w).sum())
    my_ast = float((off.AST * off.w).sum() / max((off.FGM * off.w).sum(), 1)) if len(off) else league_ast
    pace = (wavg(me, "POSS") + wavg(them, "POSS")) / 2 if len(me) and len(them) else league_pace
    return {"pace": pace, "oreb_pct": o_rate + d_rate - league_oreb, "ast_mult": my_ast / league_ast}
