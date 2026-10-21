"""Turn a slate of games into ready-to-simulate Game objects."""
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


def build_games(params, asof, activity, posmap, names, live_roster=None):
    out_ids = roster.injuries(*asof)
    games = []
    for away, home, gid, day, time, gtype in slate(asof):
        sides = []
        for team in (home, away):
            players = roster.active_players(params, activity, team, asof, posmap, out_ids, live_roster)
            qb = roster.starting_qb(players, params, team)
            sides.append(engine.build_side(params, team, players, qb, posmap, names))
        g = engine.Game(params, sides[0], sides[1], playoff=(gtype != "REG"))
        g.meta = {"game_id": gid, "home": home, "away": away, "date": day, "time": time,
                  "qb": {home: sides[0].qb, away: sides[1].qb}}
        games.append(g)
    return games


def live_roster():
    """Current rosters as (player_id, team, status) - picks up trades and returns."""
    r = props_source.roster()
    return pd.DataFrame({"player_id": r.player_id, "team": r.team, "status": r.status})
