"""Everything we need from nflverse: weekly player stats, snap counts, rosters,
the schedule and the injury report.

Past seasons are cached as parquet after the first pull; the current season is
re-downloaded every run because it changes weekly.
"""
import io
import re
import unicodedata

import pandas as pd
import requests

from . import config

SESSION = requests.Session()


def _get(url):
    r = SESSION.get(url, timeout=120)
    r.raise_for_status()
    return r.content


def _season_file(kind, path, season, refresh=False):
    """One nflverse release file for a season, cached unless it is current."""
    cache = config.CACHE_DIR / f"{kind}_{season}.parquet"
    if season != config.CURRENT_SEASON and cache.exists() and not refresh:
        return pd.read_parquet(cache)
    df = pd.read_parquet(io.BytesIO(_get(f"{config.NFLVERSE}/{path}")))
    if season != config.CURRENT_SEASON:
        cache.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(cache)
    return df


def norm_name(name):
    s = unicodedata.normalize("NFKD", str(name)).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[.'’]", "", s).replace("-", " ")
    s = re.sub(r"\b(jr|sr|ii|iii|iv|v)\b", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return config.NAME_ALIASES.get(s, s)


def schedule():
    df = pd.read_csv(io.BytesIO(_get(config.SCHEDULE_CSV)))
    df = df[df.season.isin(config.SEASONS)].copy()
    for c in ("home_team", "away_team"):
        df[c] = df[c].map(config.team_code)
    df["season_type"] = df.game_type.map(lambda t: "REG" if t == "REG" else "POST")
    return df


def weekly_stats(refresh=False):
    """All player-games, every position, every season in SEASONS."""
    frames = [_season_file("stats", f"stats_player/stats_player_week_{s}.parquet", s, refresh)
              for s in config.SEASONS]
    df = pd.concat(frames, ignore_index=True)
    for c in ("team", "opponent_team"):
        df[c] = df[c].map(config.team_code)
    return df


def snap_counts(refresh=False):
    frames = []
    for s in config.SEASONS:
        try:
            frames.append(_season_file("snaps", f"snap_counts/snap_counts_{s}.parquet", s, refresh))
        except requests.HTTPError:
            print(f"  snap counts {s}: not published")
    df = pd.concat(frames, ignore_index=True)
    df["team"] = df.team.map(config.team_code)
    df["key"] = df.player.map(norm_name)
    return df[["game_id", "team", "key", "offense_pct"]]


def roster():
    """Skill players on current rosters, one row each (latest week)."""
    df = _season_file("roster", f"rosters/roster_{config.CURRENT_SEASON}.parquet", config.CURRENT_SEASON)
    df = df[df.position.isin(config.SKILL_POSITIONS) & df.gsis_id.notna()].copy()
    if "week" in df:
        df = df.sort_values("week").groupby("gsis_id").tail(1)
    # Drop only players who have left the team. Practice-squad (DEV) players get
    # elevated and carry lines, and exempt (EXE) players are still on the team.
    df = df[~df.status.isin(["CUT", "RET", "TRD"]) & ~df.status.fillna("").str.startswith("W")]
    df["team"] = df.team.map(config.team_code)
    return pd.DataFrame({
        "player_id": df.gsis_id, "name": df.full_name, "team": df.team,
        "pos": df.position, "exp": df.years_exp.fillna(0).astype(int),
        "headshot": df.headshot_url.fillna(""), "status": df.status.fillna(""),
    }).reset_index(drop=True)


def injuries():
    """This week's injury report for the current season."""
    try:
        df = _season_file("injuries", f"injuries/injuries_{config.CURRENT_SEASON}.parquet",
                          config.CURRENT_SEASON)
    except requests.HTTPError:
        return pd.DataFrame()
    if df.empty:
        return df
    df = df[df.week == df.week.max()].copy()
    df["team"] = df.team.map(config.team_code)
    return df
