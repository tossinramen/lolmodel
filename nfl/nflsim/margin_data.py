"""Play-by-play with nflverse's EPA, for the game-level margin model.

The engine's cache (data.py) keeps the columns the simulator needs; the margin
model wants efficiency columns (EPA, success) that the engine never used, so
they are cached separately here, one parquet per season.
"""
import io
import sys

import pandas as pd
import requests

from nflprops import config

from .data import FIRST_SEASON, PBP_URL

CACHE = config.CACHE_DIR / "epa"
COLS = ["game_id", "season", "week", "season_type", "game_date", "posteam", "defteam", "home_team",
        "away_team", "play_type", "pass", "rush", "qb_dropback", "qb_scramble", "sack", "epa", "success",
        "passer_player_id", "rusher_player_id", "down", "ydstogo", "yardline_100", "qtr",
        "half_seconds_remaining", "wp", "score_differential", "interception", "fumble_lost", "penalty",
        "cpoe", "qb_epa", "air_yards", "yards_gained", "first_down", "touchdown", "qb_kneel", "qb_spike",
        "result", "spread_line", "home_score", "away_score"]
SCHEDULE_CSV = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"


def season_epa(season, refresh=False):
    path = CACHE / f"pbp_epa_{season}.parquet"
    if path.exists() and not refresh and season != config.CURRENT_SEASON:
        return pd.read_parquet(path)
    r = requests.get(PBP_URL.format(season=season), timeout=600)
    r.raise_for_status()
    df = pd.read_parquet(io.BytesIO(r.content))
    df = df[[c for c in COLS if c in df.columns]]
    CACHE.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path)
    return df


def load_epa(refresh_current=True):
    frames = [season_epa(s, refresh=(s == config.CURRENT_SEASON and refresh_current))
              for s in range(FIRST_SEASON, config.CURRENT_SEASON + 1)]
    df = pd.concat(frames, ignore_index=True)
    for c in ("posteam", "defteam", "home_team", "away_team"):
        df[c] = df[c].map(lambda v: config.team_code(v) if isinstance(v, str) else v)
    return df


def load_schedule():
    """Every game 1999-now with closing lines, rest, QBs, roof and weather (nfldata games.csv)."""
    s = pd.read_csv(SCHEDULE_CSV)
    for c in ("home_team", "away_team"):
        s[c] = s[c].map(lambda v: config.team_code(v) if isinstance(v, str) else v)
    return s


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    for s in range(FIRST_SEASON, config.CURRENT_SEASON + 1):
        d = season_epa(s)
        print(s, len(d), flush=True)
