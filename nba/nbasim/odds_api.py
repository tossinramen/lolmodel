"""The Odds API (the-odds-api.com): historical NBA and NFL player-prop prices for the backtests.

Only the backtests use it - the daily boards keep reading FanDuel and
Underdog directly, for free.

Every response is cached on disk (nba/data/odds_api/), so a request is only
ever paid for once, and every paid call is logged with its cost in
ledger.csv. Credits (20,000 a month on this plan):

    historical events list                  1
    historical event odds (player props)   10 x markets returned x regions
                                            (up to 10 bookmakers = 1 region)

The key is ODDS_API_KEY in the repo's .env (gitignored) or the environment.

    python -m nbasim.odds_api --status
    python -m nbasim.odds_api --pull 2025-26 --days 30 --budget 9000          # NBA: 30 game days
    python -m nbasim.odds_api --pull-nfl 2025 --weeks 3,5,7 --budget 3000     # NFL: whole weeks

Saved (flattened, one row per book x market x player x side x line):
    nba/data/odds_api/props_<season>.parquet
    nfl/data/odds_api/props_<season>.parquet
"""
import argparse
import csv
import hashlib
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

from nbaprops import config

from . import data

BASE = "https://api.the-odds-api.com/v4"
SPORT = "basketball_nba"
NFL = "americanfootball_nfl"
CACHE = data.CACHE.parent / "odds_api"
NFL_OUT = config.ROOT.parent / "nfl" / "data" / "odds_api"
LEDGER = CACHE / "ledger.csv"
RESERVE = 500            # never spend the account below this many credits
# FanDuel is what the board uses; the rest come free (10 books = one region's cost)
BOOKS = ["fanduel", "draftkings", "pinnacle", "betmgm", "williamhill_us", "espnbet", "fanatics", "betrivers",
         "bovada", "betonlineag"]
PROP_MARKETS = {
    "player_points": "pts", "player_rebounds": "reb", "player_assists": "ast",
    "player_points_rebounds_assists": "pra", "player_points_rebounds": "pr", "player_points_assists": "pa",
    "player_rebounds_assists": "ra",
    "player_points_alternate": "pts", "player_rebounds_alternate": "reb", "player_assists_alternate": "ast",
    "player_points_rebounds_assists_alternate": "pra", "player_points_rebounds_alternate": "pr",
    "player_points_assists_alternate": "pa", "player_rebounds_assists_alternate": "ra",
    # NFL (the nflsim categories)
    "player_pass_yds": "pyd", "player_pass_tds": "ptd", "player_pass_completions": "cmp",
    "player_pass_attempts": "att", "player_pass_interceptions": "int", "player_rush_yds": "ryd",
    "player_rush_attempts": "car", "player_receptions": "rec", "player_reception_yds": "reyd",
    "player_rush_reception_yds": "rry", "player_anytime_td": "td",
    "player_pass_yds_alternate": "pyd", "player_pass_tds_alternate": "ptd", "player_rush_yds_alternate": "ryd",
    "player_receptions_alternate": "rec", "player_reception_yds_alternate": "reyd",
    "player_rush_reception_yds_alternate": "rry",
}


def api_key():
    k = os.environ.get("ODDS_API_KEY")
    if k:
        return k
    env = config.ROOT.parent / ".env"
    for line in env.read_text(encoding="utf-8").splitlines() if env.exists() else []:
        if line.strip().startswith("ODDS_API_KEY="):
            return line.split("=", 1)[1].strip().strip('"').strip("'")
    raise RuntimeError("ODDS_API_KEY is not set (add it to the repo's .env)")


def remaining():
    """Credits left as of the last paid call (None before the first)."""
    if not LEDGER.exists():
        return None
    rows = LEDGER.read_text(encoding="utf-8").strip().splitlines()
    return int(rows[-1].split(",")[-1]) if len(rows) > 1 else None


def _log(path, params, r):
    new = not LEDGER.exists()
    with LEDGER.open("a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "path", "date", "markets", "cost", "used", "remaining"])
        w.writerow([datetime.now(timezone.utc).isoformat(timespec="seconds"), path, params.get("date", ""),
                    params.get("markets", ""), r.headers.get("x-requests-last"), r.headers.get("x-requests-used"),
                    r.headers.get("x-requests-remaining")])


def get(path, **params):
    """GET {BASE}/{path}, cached on disk by path + params (never the key). Returns the JSON body (None on 404/422)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    ident = json.dumps([path, sorted(params.items())])
    f = CACHE / f"{hashlib.sha1(ident.encode()).hexdigest()}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))["body"]
    left = remaining()
    if left is not None and left < RESERVE:
        raise RuntimeError(f"only {left} credits left (reserve {RESERVE}); not spending more")
    for attempt in range(4):
        r = requests.get(f"{BASE}/{path}", params={**params, "apiKey": api_key()}, timeout=60)
        if r.status_code == 429:                      # rate limited: back off
            time.sleep(2 + 3 * attempt)
            continue
        break
    _log(path, params, r)
    if r.status_code in (404, 422):
        body = None
    else:
        r.raise_for_status()
        body = r.json()
    f.write_text(json.dumps({"path": path, "params": params, "body": body}), encoding="utf-8")
    return body


# ------------------------------------------------------------------ historical player props
def day_events(d, sport=SPORT, days=1):
    """Games starting on ET dates d .. d + days - 1, as listed that morning:
    [{id, commence_time, home_team, away_team}]."""
    body = get(f"historical/sports/{sport}/events", date=f"{d}T14:00:00Z")
    last = (datetime.fromisoformat(d) + timedelta(days=days - 1)).strftime("%Y-%m-%d")
    out = []
    for e in (body or {}).get("data", []):
        t = datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00"))
        if d <= t.astimezone(config.ET).strftime("%Y-%m-%d") <= last:
            out.append(e)
    return out


def event_props(e, markets, minutes_before=60, sport=SPORT):
    """Prop prices for one game as they stood `minutes_before` tip-off."""
    t = datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00")) - timedelta(minutes=minutes_before)
    return get(f"historical/sports/{sport}/events/{e['id']}/odds", date=t.strftime("%Y-%m-%dT%H:%M:%SZ"),
               bookmakers=",".join(BOOKS), markets=",".join(markets), oddsFormat="american")


def rows_of(body, d, team=None):
    """Flatten an event-odds response: one row per book x market x player x side x line.
    team: full name -> code (NBA's by default)."""
    if team is None:
        from nbaprops.books import team_from_name as team
    ev = (body or {}).get("data") or {}
    home, away = team(ev.get("home_team", "")), team(ev.get("away_team", ""))
    rows = []
    for bk in ev.get("bookmakers", []):
        for m in bk.get("markets", []):
            cat = PROP_MARKETS.get(m["key"])
            if not cat:
                continue
            for o in m.get("outcomes", []):
                if o.get("price") is None:
                    continue
                if o.get("point") is None:             # yes/no markets (anytime TD): "1 or more"
                    if o["name"] not in ("Yes", "No"):
                        continue
                    o = {**o, "name": "Over" if o["name"] == "Yes" else "Under", "point": 0.5}
                rows.append({"date": d, "event": ev.get("id"), "commence": ev.get("commence_time"),
                             "home": home, "away": away, "book": bk["key"],
                             "market": m["key"], "alt": m["key"].endswith("_alternate"), "cat": cat,
                             "name": o.get("description", ""), "side": o["name"], "line": float(o["point"]),
                             "price": int(o["price"]), "snap": body.get("timestamp")})
    return rows


def pull(season, days, markets, budget, minutes_before=60):
    """Props for every game on `days` evenly spaced game days of `season` (regular season),
    stopping before `budget` credits are spent. Returns the flattened rows (also saved)."""
    from . import model as M
    P, T, L = data.player_logs([season]), data.team_logs([season]), data.all_lines([season])
    G = M.build_games(P, T, L)
    G = G[(G.season == season) & (G.season_type == "Regular Season")]
    dates = sorted(G.date.unique())
    step = max(1, len(dates) // days)
    pick = dates[step // 2::step][:days]
    start = remaining()
    rows = []
    for d in pick:
        for e in day_events(d):
            left = remaining()
            if start is not None and left is not None and start - left + 10 * len(markets) > budget:
                print(f"  budget reached ({start - left} credits spent)")
                return finish(rows, season)
            rows += rows_of(event_props(e, markets, minutes_before), d)
        print(f"  {d}: {len(rows)} prices so far, {remaining()} credits left", flush=True)
    return finish(rows, season)


def finish(rows, season, out_dir=CACHE):
    D = pd.DataFrame(rows)
    if len(D):
        out_dir.mkdir(parents=True, exist_ok=True)
        D.to_parquet(out_dir / f"props_{season}.parquet")
    return D


def pull_nfl(season, weeks, markets, budget, minutes_before=60):
    """Props for every game of the given regular-season weeks (week 1 kicks off the
    Thursday after Labor Day), an hour before each kickoff."""
    import calendar
    sept = calendar.monthcalendar(season, 9)
    labor_day = next(w[calendar.MONDAY] for w in sept if w[calendar.MONDAY])
    kickoff = datetime(season, 9, labor_day) + timedelta(days=3)
    start = remaining()
    rows = []
    for wk in weeks:
        thu = (kickoff + timedelta(weeks=wk - 1)).strftime("%Y-%m-%d")
        for e in day_events(thu, NFL, days=6):                  # Thursday through Tuesday
            left = remaining()
            if start is not None and left is not None and start - left + 10 * len(markets) > budget:
                print(f"  budget reached ({start - left} credits spent)")
                return finish(rows, season, NFL_OUT)
            d = datetime.fromisoformat(e["commence_time"].replace("Z", "+00:00")).astimezone(config.ET).strftime("%Y-%m-%d")
            for r in rows_of(event_props(e, markets, minutes_before, NFL), d, NFL_TEAMS.get):
                rows.append({**r, "week": wk})
        print(f"  {season} week {wk}: {len(rows)} prices so far, {remaining()} credits left", flush=True)
    return finish(rows, season, NFL_OUT)


def pull_nfl_lines(seasons, budget, weekday_offset=-2, hour=16):
    """Early-week spreads (Tuesday noon ET by default: kickoff Thursday - 2 days) for every
    regular-season week: one snapshot covers the whole week's games (10 credits)."""
    import calendar
    start = remaining()
    rows = []
    for season in seasons:
        sept = calendar.monthcalendar(season, 9)
        labor_day = next(w[calendar.MONDAY] for w in sept if w[calendar.MONDAY])
        kickoff = datetime(season, 9, labor_day) + timedelta(days=3)
        for wk in range(1, 19):
            thu = kickoff + timedelta(weeks=wk - 1)
            left = remaining()
            if start is not None and left is not None and start - left + 10 > budget:
                print(f"  budget reached ({start - left} credits spent)")
                return finish(rows, "lines_open", NFL_OUT)
            snap = (thu + timedelta(days=weekday_offset)).replace(hour=hour)
            body = get(f"historical/sports/{NFL}/odds", date=snap.strftime("%Y-%m-%dT%H:%M:%SZ"),
                       bookmakers=",".join(BOOKS), markets="spreads", oddsFormat="american")
            lo, hi = thu - timedelta(days=1), thu + timedelta(days=6)
            for ev in (body or {}).get("data", []):
                t = datetime.fromisoformat(ev["commence_time"].replace("Z", "+00:00")).replace(tzinfo=None)
                if not lo <= t <= hi:
                    continue
                home, away = NFL_TEAMS.get(ev["home_team"]), NFL_TEAMS.get(ev["away_team"])
                for bk in ev.get("bookmakers", []):
                    for m in bk.get("markets", []):
                        for o in m.get("outcomes", []):
                            if o.get("name") == ev["home_team"] and o.get("point") is not None:
                                rows.append({"season": season, "week": wk, "home": home, "away": away,
                                             "commence": ev["commence_time"], "book": bk["key"],
                                             "home_line": float(o["point"]), "price": o.get("price"),
                                             "snap": body.get("timestamp")})
        print(f"  {season}: {len(rows)} lines so far, {remaining()} credits left", flush=True)
    return finish(rows, "lines_open", NFL_OUT)


# nflverse's codes (as in nflprops.config.TEAMS)
NFL_TEAMS = {
    "Arizona Cardinals": "ARI", "Atlanta Falcons": "ATL", "Baltimore Ravens": "BAL", "Buffalo Bills": "BUF",
    "Carolina Panthers": "CAR", "Chicago Bears": "CHI", "Cincinnati Bengals": "CIN", "Cleveland Browns": "CLE",
    "Dallas Cowboys": "DAL", "Denver Broncos": "DEN", "Detroit Lions": "DET", "Green Bay Packers": "GB",
    "Houston Texans": "HOU", "Indianapolis Colts": "IND", "Jacksonville Jaguars": "JAX", "Kansas City Chiefs": "KC",
    "Las Vegas Raiders": "LV", "Los Angeles Chargers": "LAC", "Los Angeles Rams": "LA", "Miami Dolphins": "MIA",
    "Minnesota Vikings": "MIN", "New England Patriots": "NE", "New Orleans Saints": "NO", "New York Giants": "NYG",
    "New York Jets": "NYJ", "Philadelphia Eagles": "PHI", "Pittsburgh Steelers": "PIT", "San Francisco 49ers": "SF",
    "Seattle Seahawks": "SEA", "Tampa Bay Buccaneers": "TB", "Tennessee Titans": "TEN", "Washington Commanders": "WAS",
}


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--status", action="store_true")
    ap.add_argument("--pull", metavar="SEASON")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("--budget", type=int, default=9000)
    ap.add_argument("--markets", default="player_points_alternate,player_rebounds_alternate,player_assists_alternate,"
                                        "player_points_rebounds_assists_alternate")
    ap.add_argument("--pull-nfl", metavar="SEASON", type=int)
    ap.add_argument("--nfl-lines", metavar="SEASONS", help="early-week NFL spreads, e.g. 2021,2022,2023")
    ap.add_argument("--weeks", default="3,5,7,9,11,13,15")
    ap.add_argument("--nfl-markets", default="player_pass_yds_alternate,player_rush_yds_alternate,"
                                            "player_reception_yds_alternate,player_receptions_alternate,"
                                            "player_pass_tds_alternate,player_anytime_td")
    args = ap.parse_args()
    if args.status:
        r = requests.get(f"{BASE}/sports", params={"apiKey": api_key()}, timeout=30)   # free call
        print(f"credits: {r.headers.get('x-requests-remaining')} left, {r.headers.get('x-requests-used')} used this month")
    if args.pull:
        D = pull(args.pull, args.days, args.markets.split(","), args.budget)
        print(f"{len(D)} prices, {D.event.nunique() if len(D) else 0} games -> {CACHE / f'props_{args.pull}.parquet'}")
    if args.nfl_lines:
        D = pull_nfl_lines([int(s) for s in args.nfl_lines.split(",")], args.budget)
        print(f"{len(D)} lines -> {NFL_OUT / 'props_lines_open.parquet'}")
    if args.pull_nfl:
        D = pull_nfl(args.pull_nfl, [int(w) for w in args.weeks.split(",")], args.nfl_markets.split(","), args.budget)
        print(f"{len(D)} prices, {D.event.nunique() if len(D) else 0} games -> {NFL_OUT / f'props_{args.pull_nfl}.parquet'}")


if __name__ == "__main__":
    main()
