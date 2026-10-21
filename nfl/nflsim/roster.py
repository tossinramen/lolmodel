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
RECENT_WEEKS = 12          # how far back a last appearance still counts
NEW_TEAM_FACTOR = 0.8
# Players with no history here are almost always depth; a bigger default let
# practice-squad bodies soak up 9-16% of a team's targets after normalising.
DEFAULT_SHARE = {"WR": (0.008, 0.0), "TE": (0.006, 0.0), "RB": (0.004, 0.015), "QB": (0.0, 0.005)}
OUT_STATUSES = {"Out", "Doubtful"}
# Chance a listed player actually plays, drawn afresh in every sim. On the
# 2025-26 backtest 14% of simmed targets and carries went to players who then
# didn't play (questionable scratches, depth bodies) - volume the real
# starters got. A sim where a player sits hands his share to whoever is active.
P_QUESTIONABLE = 0.70       # multiplier for a Questionable tag
P_LAST_GAME = 0.97          # took offensive snaps in the team's last game
P_RECENT = 0.60             # played in one of the two games before that, not the last
P_STALE = 0.25              # on the team, no snaps in its last three games
P_NEW = 0.85                # arrived from another team with a role there
P_UNKNOWN = 0.15            # no history anywhere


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
    # how many weeks ago, counting this season's weeks plus a whole season for each one back
    ago = (season - last.season) * 18 + (week - last.week)
    cand = set(last[(last.team == team) & (ago <= RECENT_WEEKS)].player_id)
    if roster is not None:
        # Practice squad (DEV) only counts once he has actually played recently,
        # which the activity rule above already catches.
        on_team = roster[(roster.team == team) & ~roster.status.isin(["RES", "DEV"])]
        cand |= set(on_team.player_id)
        # players the roster has moved elsewhere are no longer ours
        moved = set(roster[roster.team != team].player_id)
        cand -= moved
        cand -= set(roster[roster.status == "RES"].player_id)
    cand -= out_ids

    usage = params["usage"]
    # how recently each candidate took snaps for this team: last game / last three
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
