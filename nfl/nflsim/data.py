"""Play-by-play for the simulator: every NFL play 2018 to now, slimmed to the
columns the model fits on and cached per season.

2018 is the start because the rules and play-calling that matter most have
been stable since then (kickoff and OT tweaks aside), and every column we use
exists for every season from there. Player and team rates still weight the
recent seasons far more heavily - see params.py - so the long history mostly
feeds the slow-moving parts of the engine: play calling by situation, fourth
downs, clock behaviour, and rare events like fumbles, safeties and blocked
kicks, which need volume.
"""
import io

import pandas as pd
import pyarrow.parquet as pq
import requests

from nflprops import config

FIRST_SEASON = 2018
PBP_URL = config.NFLVERSE + "/pbp/play_by_play_{season}.parquet"

COLUMNS = [
    "game_id", "season", "week", "season_type", "game_date", "posteam", "defteam",
    "home_team", "away_team", "qtr", "game_seconds_remaining", "half_seconds_remaining",
    "down", "ydstogo", "yardline_100", "score_differential",
    "posteam_timeouts_remaining", "defteam_timeouts_remaining",
    "play_type", "pass", "rush", "qb_scramble", "sack", "qb_dropback", "complete_pass",
    "interception", "fumble", "fumble_lost", "touchdown", "pass_touchdown", "rush_touchdown",
    "return_touchdown", "td_team", "safety", "yards_gained", "air_yards", "yards_after_catch",
    "passer_player_id", "rusher_player_id", "receiver_player_id",
    "field_goal_attempt", "field_goal_result", "kick_distance",
    "extra_point_attempt", "extra_point_result", "two_point_attempt", "two_point_conv_result",
    "punt_attempt", "punt_blocked", "kickoff_attempt", "touchback",
    "penalty", "penalty_yards", "penalty_team", "no_huddle", "qb_kneel", "qb_spike",
    "timeout", "timeout_team", "out_of_bounds", "first_down", "lateral_reception",
    "drive", "fixed_drive", "roof", "wind", "temp", "home_coach", "away_coach",
    "spread_line", "total_line", "result", "total", "total_home_score", "total_away_score",
    "aborted_play", "play_deleted",
]


def seasons():
    return list(range(FIRST_SEASON, config.CURRENT_SEASON + 1))


def season_pbp(season, refresh=False):
    """One season's plays, slimmed. Finished seasons are cached; the current one never is."""
    cache = config.CACHE_DIR / f"pbp_{season}.parquet"
    if season != config.CURRENT_SEASON and cache.exists() and not refresh:
        return pd.read_parquet(cache)
    r = requests.get(PBP_URL.format(season=season), timeout=300)
    r.raise_for_status()
    table = pq.read_table(io.BytesIO(r.content), columns=COLUMNS)
    df = table.to_pandas()
    if season != config.CURRENT_SEASON:
        cache.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(cache)
    return df


def load_pbp(refresh=False, through=None):
    """All plays from 2018 on. `through` (season, week) cuts the data off so a
    backtest only ever sees what was known before the week it predicts."""
    frames = [season_pbp(s, refresh) for s in seasons()]
    df = pd.concat(frames, ignore_index=True)
    df = df[(df.play_deleted != 1) & (df.aborted_play != 1)]
    if through is not None:
        season, week = through
        df = df[(df.season < season) | ((df.season == season) & (df.week < week))]
    df["season_type"] = df.season_type.fillna("REG")
    for c in ("posteam", "defteam", "home_team", "away_team", "td_team", "penalty_team", "timeout_team"):
        df[c] = df[c].map(lambda v: config.team_code(v) if isinstance(v, str) else v)
    return df.reset_index(drop=True)


PLAYERS_URL = config.NFLVERSE + "/players/players.parquet"
SNAPS_URL = config.NFLVERSE + "/snap_counts/snap_counts_{season}.parquet"
SKILL = {"QB": "QB", "RB": "RB", "FB": "RB", "WR": "WR", "TE": "TE"}


def load_players(refresh=False):
    """Every player nflverse knows: NFL (gsis) id, Pro Football Reference id, position."""
    cache = config.CACHE_DIR / "players.parquet"
    if cache.exists() and not refresh:
        return pd.read_parquet(cache)
    r = requests.get(PLAYERS_URL, timeout=300)
    r.raise_for_status()
    df = pd.read_parquet(io.BytesIO(r.content))[["gsis_id", "pfr_id", "display_name", "position"]]
    cache.parent.mkdir(parents=True, exist_ok=True)
    df.to_parquet(cache)
    return df


def load_activity(first_season, refresh=False):
    """Which games each skill player was on the field for, from snap counts.

    Usage shares are measured over games a player was active, and play-by-play
    alone can't say that - a receiver who played but drew no targets leaves no
    trace in it. Snap counts can, but they key players by Pro Football
    Reference id, so they are mapped onto the NFL ids play-by-play uses.
    """
    players = load_players(refresh)
    pfr = players.dropna(subset=["pfr_id", "gsis_id"]).drop_duplicates("pfr_id").set_index("pfr_id")
    frames = []
    for s in range(first_season, config.CURRENT_SEASON + 1):
        cache = config.CACHE_DIR / f"snapsfull_{s}.parquet"
        if s != config.CURRENT_SEASON and cache.exists() and not refresh:
            frames.append(pd.read_parquet(cache))
            continue
        r = requests.get(SNAPS_URL.format(season=s), timeout=300)
        if r.status_code == 404:
            continue
        r.raise_for_status()
        df = pd.read_parquet(io.BytesIO(r.content))
        if s != config.CURRENT_SEASON:
            cache.parent.mkdir(parents=True, exist_ok=True)
            df.to_parquet(cache)
        frames.append(df)
    df = pd.concat(frames, ignore_index=True)
    df = df[(df.offense_snaps > 0) & df.position.isin(list(SKILL))]
    df["player_id"] = df.pfr_player_id.map(pfr.gsis_id)
    df = df.dropna(subset=["player_id"])
    df["team"] = df.team.map(config.team_code)
    df["pos_group"] = df.position.map(SKILL)
    return df[["player_id", "player", "team", "game_id", "season", "week", "pos_group",
               "offense_pct", "game_type"]].reset_index(drop=True)


def position_map(players):
    p = players.dropna(subset=["gsis_id"]).drop_duplicates("gsis_id")
    return dict(zip(p.gsis_id, p.position.map(SKILL)))


if __name__ == "__main__":
    import time
    t = time.time()
    df = load_pbp()
    print(f"{len(df):,} plays, seasons {df.season.min()}-{df.season.max()}, "
          f"{df.game_id.nunique():,} games, {time.time() - t:.0f}s")
