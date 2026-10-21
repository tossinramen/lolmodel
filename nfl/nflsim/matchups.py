"""Turn a slate of games into ready-to-simulate Game objects."""
from datetime import datetime

import pandas as pd

from nflprops import config
from nflprops import source as props_source

from . import engine, roster


def slate(asof):
    """(away, home, game_id, gameday, gametime, game_type) for every game in week `asof`."""
    sched = props_source.schedule()
    wk = sched[(sched.season == asof[0]) & (sched.week == asof[1])]
    return [(r.away_team, r.home_team, r.game_id, r.gameday, r.gametime, r.game_type)
            for r in wk.itertuples()]


def current_week(today=None):
    """(season, week) of the next games to be played: the earliest week that
    still has an unplayed game on or after today."""
    sched = props_source.schedule()
    today = today or datetime.now(config.ET).date().isoformat()
    left = sched[sched.result.isna() & (sched.gameday >= today)]
    if left.empty:
        last = sched[sched.result.notna()].sort_values(["season", "week"]).iloc[-1]
        return int(last.season), int(last.week) + 1
    first = left.sort_values(["season", "week"]).iloc[0]
    return int(first.season), int(first.week)


def ruled_out(params, out_ids, team, names):
    """Players ruled out who matter: a real share of targets or carries, or a QB."""
    out = []
    for pid in out_ids:
        u = params["usage"].get((pid, team))
        if u and (u["tgt"] >= 0.06 or u["car"] >= 0.12 or (params["players"].get(pid, {}).get("cpoe") is not None
                                                           and u["games"] >= 3 and u["tgt"] == 0 and u["car"] < 0.2)):
            out.append(names.get(pid, pid))
    return sorted(out)


def build_games(params, asof, activity, posmap, names, live_roster=None, unplayed_only=True):
    out_ids = roster.injuries(*asof)
    q_ids = roster.questionable(*asof)
    played = set()
    if unplayed_only:
        sched = props_source.schedule()
        played = set(sched[sched.result.notna()].game_id)
    games = []
    for away, home, gid, day, time, gtype in slate(asof):
        if gid in played:
            continue
        sides = []
        for team in (home, away):
            players = roster.active_players(params, activity, team, asof, posmap, out_ids, live_roster, q_ids)
            qb = roster.starting_qb(players, params, team)
            sides.append(engine.build_side(params, team, players, qb, posmap, names))
        g = engine.Game(params, sides[0], sides[1], playoff=(gtype != "REG"))
        g.meta = {"game_id": gid, "home": home, "away": away, "date": day, "time": time,
                  "qb": {home: sides[0].qb, away: sides[1].qb},
                  "out": {t: ruled_out(params, out_ids, t, names) for t in (home, away)}}
        games.append(g)
    return games


def live_roster():
    """Current rosters as (player_id, team, status) - picks up trades and returns."""
    r = props_source.roster()
    return pd.DataFrame({"player_id": r.player_id, "team": r.team, "status": r.status})
