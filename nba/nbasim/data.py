"""Data for the NBA sim and spread model.

  player logs   stats.nba.com (nba_api) every player-game, with plus-minus
  team logs     stats.nba.com every team-game (for possessions and results)
  lines         ESPN's per-game odds: closing spread, total and moneylines
                (consensus where ESPN has it, else DraftKings / ESPN BET)

Finished seasons are cached in nba/data/sim/ (gitignored) after the first pull;
the current season is refreshed on every run.

    python -m nbasim.data            # pull everything (first run ~10 minutes)
"""
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

import pandas as pd
import requests
from nba_api.stats.endpoints import leaguegamelog

from nbaprops import config

CACHE = config.DATA_DIR / "sim"
SEASONS = ["2019-20", "2020-21", "2021-22", "2022-23", "2023-24", "2024-25", "2025-26", "2026-27"]
CURRENT = SEASONS[-1]
TYPES = ["Regular Season", "PlayIn", "Playoffs"]
TIMEOUT = 60
ESPN_TEAM = {"NY": "NYK", "GS": "GSW", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX"}
BOOKS = ["consensus", "DraftKings", "ESPN BET", "Caesars Sportsbook", "Caesars", "MGM"]


def _call(fn, tries=4):
    for k in range(tries):
        try:
            return fn()
        except Exception as e:
            if k == tries - 1:
                raise
            print(f"  retry after {type(e).__name__}", flush=True)
            time.sleep(5 * (k + 1))


REUSE = 0      # seconds: reuse the current season's files if they were pulled this recently
               # (nbadfs sets it - update.py's earlier steps have just refreshed them)


def _cached(path, season):
    return path.exists() and (season != CURRENT or time.time() - path.stat().st_mtime < REUSE)


def _logs(season, kind):
    path = CACHE / f"{kind}_logs_{season}.parquet"
    if _cached(path, season):
        return pd.read_parquet(path)
    frames = []
    for st in TYPES:
        df = _call(lambda: leaguegamelog.LeagueGameLog(season=season, player_or_team_abbreviation=kind,
                                                      season_type_all_star=st, timeout=TIMEOUT).get_data_frames()[0])
        if len(df):
            df["SEASON_TYPE"] = st
            frames.append(df)
        time.sleep(0.6)
    df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    if len(df):
        df["SEASON"] = season
        df["MIN"] = pd.to_numeric(df.MIN, errors="coerce")
        df["GAME_DATE"] = pd.to_datetime(df.GAME_DATE).dt.strftime("%Y-%m-%d")
        df["HOME"] = (~df.MATCHUP.str.contains("@")).astype(int)
        df["OPP"] = df.MATCHUP.str.split(r" @ | vs\. ", regex=True).str[-1].str.strip()
    CACHE.mkdir(parents=True, exist_ok=True)
    df.to_parquet(path)
    return df


def player_logs(seasons=SEASONS):
    return pd.concat([_logs(s, "P") for s in seasons], ignore_index=True)


def team_logs(seasons=SEASONS):
    return pd.concat([_logs(s, "T") for s in seasons], ignore_index=True)


# ------------------------------------------------------------------ ESPN lines
def _get(url):
    for k in range(4):
        try:
            r = requests.get(url, timeout=30)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json()
        except Exception:
            time.sleep(2 * (k + 1))
    return None


def _num(s):
    try:
        s = str(s).replace("+", "").strip()
        return 0.0 if s.upper() in ("EVEN", "PK", "PICK") else float(s)
    except (TypeError, ValueError):
        return None


def _line(eid, home):
    j = _get(f"https://sports.core.api.espn.com/v2/sports/basketball/leagues/nba/events/{eid}/competitions/{eid}/odds")
    if not j:
        return {}
    items = [i for i in j.get("items", []) if "Live" not in i.get("provider", {}).get("name", "")]
    by = {i.get("provider", {}).get("name"): i for i in items}
    it = next((by[b] for b in BOOKS if b in by), items[0] if items else None)
    if not it:
        return {}
    ho, ao = it.get("homeTeamOdds") or {}, it.get("awayTeamOdds") or {}
    close = _num(((ho.get("close") or {}).get("pointSpread") or {}).get("american"))
    opn = _num(((ho.get("open") or {}).get("pointSpread") or {}).get("american"))
    if close is None:                          # fall back to the headline "NY -5.5"
        d = (it.get("details") or "").split()
        if len(d) == 2 and _num(d[1]) is not None:
            v = _num(d[1])
            close = v if ESPN_TEAM.get(d[0], d[0]) == home else -v
        elif d and d[0].upper() in ("EVEN", "PK"):
            close = 0.0
    tot_close = _num(((it.get("close") or {}).get("total") or {}).get("american")) or it.get("overUnder")
    tot_open = _num(((it.get("open") or {}).get("total") or {}).get("american"))
    return {"book": it.get("provider", {}).get("name"), "home_line": close, "home_line_open": opn,
            "total": tot_close, "total_open": tot_open,
            "ml_home": ho.get("moneyLine"), "ml_away": ao.get("moneyLine")}


def _season_dates(season):
    y = int(season[:4])
    d, end = date(y, 9, 25), min(date(y + 1, 7, 5), date.today())
    while d <= end:
        yield d
        d += timedelta(days=1)


def lines(season, workers=8):
    """Every game of `season` with ESPN's closing line (home_line < 0 = home favoured)."""
    path = CACHE / f"lines_{season}.parquet"
    if _cached(path, season):
        return pd.read_parquet(path)
    old = pd.read_parquet(path) if path.exists() else None
    with ThreadPoolExecutor(workers) as ex:
        boards = list(ex.map(lambda d: (d, _get("https://site.api.espn.com/apis/site/v2/sports/basketball/nba/"
                                                f"scoreboard?dates={d:%Y%m%d}")), _season_dates(season)))
    games = []
    for d, b in boards:
        for e in (b or {}).get("events", []):
            c = e["competitions"][0]
            side = {t["homeAway"]: t for t in c["competitors"]}
            if "home" not in side or "away" not in side:
                continue
            ab = lambda t: ESPN_TEAM.get(t["team"].get("abbreviation", "?"), t["team"].get("abbreviation", "?"))
            done = c.get("status", {}).get("type", {}).get("completed", False)
            games.append({"espn_id": e["id"], "date": d.isoformat(), "home": ab(side["home"]), "away": ab(side["away"]),
                          "home_pts": float(side["home"].get("score") or 0) if done else None,
                          "away_pts": float(side["away"].get("score") or 0) if done else None,
                          "neutral": bool(c.get("neutralSite")), "completed": done,
                          "season_type": {1: "pre", 2: "reg", 3: "post", 5: "playin"}.get(e.get("season", {}).get("type"), "?")})
    G = pd.DataFrame(games)
    G = G[(G.home.isin(config.NBA_TEAMS)) & (G.away.isin(config.NBA_TEAMS)) & (G.season_type != "pre")]
    known = {}
    if old is not None:
        known = {r.espn_id: r._asdict() for r in old[old.home_line.notna() & old.completed].itertuples(index=False)}
    todo = [r for r in G.itertuples(index=False) if r.espn_id not in known]
    with ThreadPoolExecutor(workers) as ex:
        got = list(ex.map(lambda r: _line(r.espn_id, r.home), todo))
    rows = [dict(r._asdict(), **g) for r, g in zip(todo, got)] + [
        dict(r._asdict(), **{k: known[r.espn_id].get(k) for k in ("book", "home_line", "home_line_open", "total",
                                                                  "total_open", "ml_home", "ml_away")})
        for r in G.itertuples(index=False) if r.espn_id in known]
    out = pd.DataFrame(rows).sort_values(["date", "espn_id"]).reset_index(drop=True)
    out["season"] = season
    CACHE.mkdir(parents=True, exist_ok=True)
    out.to_parquet(path)
    return out


def all_lines(seasons=SEASONS):
    return pd.concat([lines(s) for s in seasons], ignore_index=True)


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="replace")
    t0 = time.time()
    for s in SEASONS:
        p, t = _logs(s, "P"), _logs(s, "T")
        print(f"{s}: {len(p):,} player-games, {len(t):,} team-games", flush=True)
    for s in SEASONS:
        L = lines(s)
        n = L.completed.sum()
        print(f"{s}: {len(L)} games, {n} final, lines on {L[L.completed].home_line.notna().mean():.0%} "
              f"({L.book.value_counts().head(2).to_dict()})", flush=True)
    print(f"done in {time.time() - t0:.0f}s")
