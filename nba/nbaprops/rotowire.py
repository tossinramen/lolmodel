"""Today's starting lineups and the injury report, from Rotowire.

Two different shapes, so two different approaches:

  lineups()   scraped from the HTML of nba-lineups.php. Each game is a
              `lineup is-nba` block holding the two team codes, the tip-off
              time, and a `lineup__list` per side whose first item says whether
              the lineup is confirmed or still expected. Players carry their
              slot (PG..C), a 0-100 likelihood bucket, and an injury tag.
  injuries()  straight JSON from the table endpoint the injury page's script
              calls; the page itself renders client-side and has no table in
              its HTML.

Rotowire has no depth-chart endpoint and that page is client-rendered too, so
the depth chart is derived from our own minutes instead - see build.depth().

Both are best-effort: a failure here must not take the nightly refresh down, so
update.py keeps going with whatever came back.
"""
import re

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
LINEUPS_URL = "https://www.rotowire.com/basketball/nba-lineups.php"
INJURY_URL = ("https://www.rotowire.com/basketball/tables/injury-report.php"
              "?team=ALL&pos=ALL")

SESSION = requests.Session()
SESSION.headers.update({"User-Agent": UA})

GAME_RE = re.compile(r'class="lineup is-nba".*?(?=class="lineup is-nba"|\Z)', re.S)
ABBR_RE = re.compile(r'class="lineup__abbr">([A-Z]{2,4})</div>')
TIME_RE = re.compile(r'class="lineup__time">([^<]+)<')
LIST_RE = re.compile(r'<ul class="lineup__list is-(visit|home)">(.*?)</ul>', re.S)
STATUS_RE = re.compile(r'class="lineup__status is-(\w+)"')
PLAYER_RE = re.compile(
    r'<li class="lineup__player[^"]*?is-pct-play-(\d+)[^"]*"[^>]*>\s*'
    r'<div class="lineup__pos"[^>]*>([^<]*)</div>\s*'
    r'<a title="([^"]+)"[^>]*>.*?</a>\s*'
    r'(?:<span class="lineup__inj">([^<]*)</span>)?', re.S)

# Rotowire uses a few codes the NBA feed spells differently.
TEAM_FIX = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "PHO": "PHX",
            "WSH": "WAS", "BKN": "BKN", "CHA": "CHA"}


def _team(code):
    return TEAM_FIX.get(code, code)


def lineups():
    """[{away, home, time, sides: {away|home: {status, players:[...]}}}]"""
    html = SESSION.get(LINEUPS_URL, timeout=60).text
    out = []
    for block in GAME_RE.findall(html):
        codes = ABBR_RE.findall(block)
        if len(codes) < 2:
            continue
        away, home = _team(codes[0]), _team(codes[1])
        tm = TIME_RE.search(block)
        sides = {}
        for which, body in LIST_RE.findall(block):
            st = STATUS_RE.search(body)
            players = []
            for pct, pos, name, inj in PLAYER_RE.findall(body):
                players.append({
                    "name": name.strip(), "pos": pos.strip(),
                    "pct": int(pct), "inj": (inj or "").strip() or None,
                })
            sides["away" if which == "visit" else "home"] = {
                # "confirmed" once Rotowire has it from the team, "expected"
                # while it is still their projection.
                "status": (st.group(1) if st else "expected"),
                "players": players,
            }
        if sides:
            out.append({"away": away, "home": home,
                        "time": tm.group(1).strip() if tm else "",
                        "sides": sides})
    return out


def injuries():
    """[{player, team, position, injury, status, returns}]"""
    rows = SESSION.get(INJURY_URL, timeout=60).json()
    out = []
    for r in rows:
        out.append({
            "player": r.get("player") or f"{r.get('firstname','')} {r.get('lastname','')}".strip(),
            "team": _team((r.get("team") or "").strip()),
            "position": (r.get("position") or "").strip(),
            "injury": (r.get("injury") or "").strip(),
            "status": (r.get("status") or "").strip(),
            "returns": (r.get("rDate") or "").strip(),
        })
    return out
