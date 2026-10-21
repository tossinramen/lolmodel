"""NFL player prop lines from FanDuel and Underdog.

The same unofficial JSON feeds the NBA board reads, pointed at football. Every
offer is normalized to:
  {book, name, cat, line, over, under, main, away, home, tipoff, pos}
`over`/`under` are American odds or None; `main` is False for alt ladders.
"""
import re
import time
from datetime import datetime, timedelta, timezone

import requests

from . import config

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA, "Accept": "application/json"})


def _american(v):
    if v in (None, ""):
        return None
    try:
        return int(str(v).replace("+", ""))
    except ValueError:
        return None


# ---------------------------------------------------------------- Underdog
UD_URL = "https://api.underdogfantasy.com/v1/over_under_lines"
UD_STATS = {
    "passing_yds": "pyd", "passing_tds": "ptd", "passing_comps": "cmp", "passing_att": "att",
    "passing_ints": "int", "rushing_yds": "ryd", "rushing_att": "car", "receiving_yds": "reyd",
    "receiving_rec": "rec", "receiving_tgts": "tgt", "rush_rec_yds": "rry",
    "passing_and_rushing_yds": "pry", "rush_rec_tds": "td",
}


def underdog():
    d = SESSION.get(UD_URL, timeout=60).json()
    players = {p["id"]: p for p in d["players"] if p.get("sport_id") == "NFL"}
    games = {g["id"]: g for g in d["games"] if g.get("sport_id") == "NFL"}
    apps = {a["id"]: a for a in d["appearances"] if a["player_id"] in players}
    offers = []
    for line in d["over_under_lines"]:
        stat = line["over_under"]["appearance_stat"]
        app = apps.get(stat["appearance_id"])
        cat = UD_STATS.get(stat["stat"])
        if not app or not cat or line.get("status") != "active":
            continue
        game = games.get(app["match_id"])
        if not game or " @ " not in game["title"]:
            continue
        away, home = (config.team_code(t.strip()) for t in game["title"].split(" @ "))
        p = players[app["player_id"]]
        odds = {o["choice"]: _american(o.get("american_price")) for o in line["options"]}
        offers.append({
            "book": "UD", "name": f"{p['first_name']} {p['last_name']}", "cat": cat,
            "line": float(line["stat_value"]), "over": odds.get("higher"), "under": odds.get("lower"),
            "main": True, "away": away, "home": home,
            "tipoff": game["scheduled_at"], "pos": p.get("position_name") or "",
        })
    return offers


# ---------------------------------------------------------------- FanDuel
FD_BASE = "https://sbapi.nj.sportsbook.fanduel.com/api"
FD_KEY = "FhMFpcPWXMeyZxOx"  # public key embedded in sportsbook.fanduel.com
FD_TABS = ["passing-props", "receiving-props", "rushing-props", "td-scorer-props"]
FD_STATS = {
    "PASSING_YARDS": "pyd", "PASSING_TOUCHDOWNS": "ptd", "PASSING_ATTEMPTS": "att",
    "PASSING_COMPLETIONS": "cmp", "PASSING_INTERCEPTIONS": "int", "INTERCEPTIONS": "int",
    "RUSHING_YARDS": "ryd", "RUSHING_ATTEMPTS": "car", "RECEIVING_YARDS": "reyd",
    "RECEPTIONS": "rec", "RUSHING_+_RECEIVING_YARDS": "rry", "PASSING_+_RUSHING_YARDS": "pry",
}
TIER_RE = re.compile(r"_(HIGH|MEDIUM|LOW)$")
ALT_RUNNER_RE = re.compile(r"^(.*?) (\d+)\+ ")


def _fd_get(path, **params):
    r = SESSION.get(f"{FD_BASE}/{path}", params={"_ak": FD_KEY, **params}, timeout=60)
    r.raise_for_status()
    return r.json()


def _fd_events(now):
    d = _fd_get("content-managed-page", page="CUSTOM", customPageId="nfl", timezone="America/New_York")
    horizon = now + timedelta(days=config.LOOKAHEAD_DAYS)
    out = []
    for e in d["attachments"]["events"].values():
        name = e["name"]
        if " @ " not in name or "(" in name:
            continue
        away, home = (config.TEAMS.get(s.strip()) for s in name.split(" @ "))
        start = datetime.fromisoformat(e["openDate"].replace("Z", "+00:00"))
        if away and home and now < start < horizon:
            out.append({"id": e["eventId"], "away": away, "home": home, "tipoff": e["openDate"]})
    return out


def _odds(runner):
    try:
        return int(runner["winRunnerOdds"]["americanDisplayOdds"]["americanOdds"])
    except (KeyError, TypeError, ValueError):
        return None


def _fd_parse_market(m, ev):
    mtype = TIER_RE.sub("", re.sub(r"^PLAYER_[A-Z]_", "", m["marketType"]))
    runners = [r for r in m.get("runners", []) if r.get("runnerStatus") == "ACTIVE"]
    base = {"book": "FD", "away": ev["away"], "home": ev["home"], "tipoff": ev["tipoff"], "pos": ""}
    out = []
    if mtype.startswith("ALT_") and mtype[4:] in FD_STATS:
        # "Caleb Williams 175+ Yards" - one over-only rung of a ladder
        for r in runners:
            mm = ALT_RUNNER_RE.match(r["runnerName"])
            if mm:
                out.append({**base, "name": mm.group(1), "cat": FD_STATS[mtype[4:]],
                            "line": int(mm.group(2)) - 0.5, "over": _odds(r), "under": None,
                            "main": False})
    elif mtype in FD_STATS:
        sides = {}
        for r in runners:
            mm = re.match(r"^(.*) (Over|Under)$", r["runnerName"])
            if mm:
                sides.setdefault((mm.group(1), r.get("handicap")), {})[mm.group(2)] = _odds(r)
        for (name, line), s in sides.items():
            out.append({**base, "name": name, "cat": FD_STATS[mtype], "line": float(line),
                        "over": s.get("Over"), "under": s.get("Under"), "main": True})
    elif mtype in ("ANY_TIME_TOUCHDOWN_SCORER", "TO_SCORE_2+_TOUCHDOWNS"):
        two = mtype.startswith("TO_SCORE_2")
        for r in runners:
            if r["runnerName"].endswith(" Defense"):   # team D/ST, not a player
                continue
            out.append({**base, "name": r["runnerName"], "cat": "td", "line": 1.5 if two else 0.5,
                        "over": _odds(r), "under": None, "main": not two})
    return out


def fanduel():
    now = datetime.now(timezone.utc)
    offers = []
    for ev in _fd_events(now):
        seen = set()
        for tab in FD_TABS:
            try:
                d = _fd_get("event-page", eventId=ev["id"], tab=tab)
            except requests.RequestException as e:
                print(f"  FanDuel {ev['away']}@{ev['home']} {tab}: {e}")
                continue
            for mid, m in d.get("attachments", {}).get("markets", {}).items():
                if mid in seen or m.get("marketStatus") != "OPEN" or m.get("eventId") != ev["id"]:
                    continue
                seen.add(mid)
                offers.extend(_fd_parse_market(m, ev))
            time.sleep(0.4)
        print(f"  FanDuel {ev['away']} @ {ev['home']}: done")
    return offers


def fetch_all():
    """All offers from every book that responds; failures are reported, not raised."""
    offers = []
    for name, fn in [("Underdog", underdog), ("FanDuel", fanduel)]:
        try:
            got = fn()
            print(f"  {name}: {len(got)} lines")
            offers.extend(got)
        except Exception as e:
            print(f"  {name} failed: {type(e).__name__}: {e}")
    return offers
