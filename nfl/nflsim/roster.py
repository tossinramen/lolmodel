"""Who plays in a game, and how much of the offence each player gets.

Same rules for the live forecast and the backtest, so the backtest grades the
thing that actually ships:

  candidates  players whose most recent game (before this week) was for this
              team and recent enough to still be in the rotation, plus - live
              only - anyone the current roster puts on the team, which picks up
              trades and players returning from long absences.
  removed     anyone listed Out or Doubtful on that week's injury report, and
              anyone on injured reserve.
  usage       each player's target and carry share from games he was active
              for this team; a new arrival brings 80% of his share elsewhere;
              anyone with no history gets a small default for his position.
              Shares are then renormalised over who is actually playing, so a
              missing WR1's targets flow to the others in proportion.
"""
import io

import pandas as pd
import requests

from nflprops import config

INJ_URL = config.NFLVERSE + "/injuries/injuries_{season}.parquet"
RECENT_WEEKS = 12
NEW_TEAM_FACTOR = 0.8
DEFAULT_SHARE = {"WR": (0.008, 0.0), "TE": (0.006, 0.0), "RB": (0.004, 0.015), "QB": (0.0, 0.005)}
OUT_STATUSES = {"Out", "Doubtful"}
P_QUESTIONABLE = 0.70
P_LAST_GAME = 0.97
P_RECENT = 0.60
P_STALE = 0.25
P_NEW = 0.85
P_UNKNOWN = 0.15


def _injury_frame(season, refresh=False):
    cache = config.CACHE_DIR / f"injuries_{season}.parquet"
    if season != config.CURRENT_SEASON and cache.exists() and not refresh:
        df = pd.read_parquet(cache)
    else:
        r = requests.get(INJ_URL.format(season=season), timeout=120)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        df = pd.read_parquet(io.BytesIO(r.content))
        if season != config.CURRENT_SEASON:
            cache.parent.mkdir(parents=True, exist_ok=True)
            df.to_parquet(cache)
    return df


def injuries(season, week, refresh=False):
    """Names ruled Out/Doubtful for (season, week), keyed by NFL id."""
    df = _injury_frame(season, refresh)
    if df is None or not len(df):
        return set()
    wk = df[(df.week == week) & df.report_status.isin(OUT_STATUSES)]
    return set(wk.gsis_id.dropna())


def questionable(season, week, refresh=False):
    df = _injury_frame(season, refresh)
    if df is None or not len(df):
        return set()
    wk = df[(df.week == week) & (df.report_status == "Questionable")]
    return set(wk.gsis_id.dropna())


def active_players(params, activity, team, asof, posmap, out_ids, roster=None, q_ids=frozenset()):
    """[(player_id, pos_group, tgt_share, car_share)] for one team in week `asof`."""
    season, week = asof
    hist = activity[(activity.season < season) | ((activity.season == season) & (activity.week < week))]
    last = hist.sort_values(["season", "week"]).groupby("player_id").tail(1)
    ago = (season - last.season) * 18 + (week - last.week)
    cand = set(last[(last.team == team) & (ago <= RECENT_WEEKS)].player_id)
    if roster is not None:
        on_team = roster[(roster.team == team) & ~roster.status.isin(["RES", "DEV"])]
        cand |= set(on_team.player_id)
        moved = set(roster[roster.team != team].player_id)
        cand -= moved
        cand -= set(roster[roster.status == "RES"].player_id)
    cand -= out_ids

    usage = params["usage"]
    team_games = (hist[hist.team == team][["season", "week", "game_id"]].drop_duplicates()
                  .sort_values(["season", "week"]).game_id.tolist())
    last1 = set(hist[(hist.team == team) & hist.game_id.isin(team_games[-1:])].player_id)
    last3 = set(hist[(hist.team == team) & hist.game_id.isin(team_games[-3:])].player_id)
    out = []
    for pid in cand:
        pos = posmap.get(pid)
        if pos not in ("QB", "RB", "WR", "TE"):
            continue
        u = usage.get((pid, team))
        if pid in last1:
            p_play = P_LAST_GAME
        elif pid in last3:
            p_play = P_RECENT
        elif u is not None and u["games"] > 0:
            p_play = P_STALE
        elif any(p == pid for (p, t) in usage):
            p_play = P_NEW
        else:
            p_play = P_UNKNOWN
        if pid in q_ids:
            p_play *= P_QUESTIONABLE
        if u is not None and u["games"] > 0:
            tgt, car = u["tgt"], u["car"]
        else:
            other = [v for (p, t), v in usage.items() if p == pid]
            if other:
                best = max(other, key=lambda v: v["w"])
                tgt, car = best["tgt"] * NEW_TEAM_FACTOR, best["car"] * NEW_TEAM_FACTOR
            else:
                tgt, car = DEFAULT_SHARE[pos]
        out.append((pid, pos, tgt, car, u["w"] if u else 0.0, p_play))
    return out


def starting_qb(players, params, team):
    """The active QB who has carried this offence most recently."""
    qbs = [p for p in players if p[1] == "QB"]
    if not qbs:
        return None
    usage = params["usage"]
    return max(qbs, key=lambda p: usage.get((p[0], team), {}).get("w", 0.0))[0]
