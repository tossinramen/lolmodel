"""Shot locations, shot types and fouls from ESPN's play-by-play, for the player page (shot chart, shot types,
opponent zone defence, fouls in the game card).

stats.nba.com and cdn.nba.com both refuse this connection (Dec 2026), so this uses ESPN's public summary feed,
which carries every field-goal attempt with court coordinates and a shot type, and each player's fouls.

    python -m nbaprops.espn_shots          # fetch any finished games not cached yet, write the site file

Per-game JSON is cached in nba/data/espn_pbp/ (gitignored). Output: lol-site/public/nba_shots.json
  players: {pid: [[date, opp, x, y, made, pts3, type], ...]}   x 0-50 ft across, y ft from the baseline
  types:   [shot type names]                                     (index used in the rows above)
  fouls:   {pid: {date: fouls}}
  defense: {team: {zone: [fgm, fga]}}  what opponents shot against that team, by zone
  espn_id: {pid: ESPN athlete id}      (ESPN headshots: cdn.nba.com refuses this connection)
"""
import json
import sys
import time
import unicodedata
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

from nbaprops import config

CACHE = config.DATA_DIR / "espn_pbp"
OUT = config.ROOT.parent / "lol-site" / "public" / "nba_shots.json"
BOARD = config.ROOT.parent / "lol-site" / "public" / "board.json"
ESPN_TEAM = {"NY": "NYK", "GS": "GSW", "SA": "SAS", "NO": "NOP", "UTAH": "UTA", "WSH": "WAS", "PHO": "PHX"}
SUMMARY = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={}"


def _get(url):
    for k in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            return json.loads(urllib.request.urlopen(req, timeout=30).read())
        except Exception:
            time.sleep(2 * (k + 1))
    return None


def _key(name):
    n = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode().lower()
    n = "".join(c for c in n if c.isalnum() or c == " ")
    return " ".join(w for w in n.split() if w not in ("jr", "sr", "ii", "iii", "iv"))


HOOP_Y = 1.0     # fitted on ESPN's "N-foot" play text: mean distance error 0.38 ft (baseline is ~5.25 ft behind)


def zone(x, y, pts3):
    """Court zone from ESPN coordinates: x 0-50 across, hoop at (25, 1.0), baseline at y ~ -4.25."""
    d = ((x - 25) ** 2 + (y - HOOP_Y) ** 2) ** 0.5
    if pts3:
        return "corner3" if y <= HOOP_Y - 5.25 + 14 else "above3"     # corner three: within 14 ft of the baseline
    if d <= 4:
        return "rim"                                               # restricted area
    if abs(x - 25) <= 8 and y <= HOOP_Y - 5.25 + 19:
        return "paint"                                             # the lane: 16 ft wide, 19 ft deep
    return "mid"


def fetch_game(espn_id):
    path = CACHE / f"{espn_id}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    s = _get(SUMMARY.format(espn_id))
    if not s or not s.get("plays"):
        return None
    comp = s["header"]["competitions"][0]
    if not comp.get("status", {}).get("type", {}).get("completed"):
        return None
    teams = {c["team"]["id"]: ESPN_TEAM.get(c["team"]["abbreviation"], c["team"]["abbreviation"]) for c in comp["competitors"]}
    athletes, fouls = {}, {}
    for side in s.get("boxscore", {}).get("players", []):
        tm = teams.get(side["team"]["id"])
        st = side["statistics"][0]
        fi = st["keys"].index("fouls") if "fouls" in st["keys"] else None
        for a in st["athletes"]:
            aid = a["athlete"]["id"]
            athletes[aid] = (a["athlete"]["displayName"], tm)
            if fi is not None and a.get("stats"):
                try:
                    fouls[aid] = int(a["stats"][fi])
                except (ValueError, IndexError):
                    pass
    shots = []
    for p in s["plays"]:
        if not p.get("shootingPlay") or "Free Throw" in p["type"]["text"] or not p.get("coordinate"):
            continue
        c, who = p["coordinate"], (p.get("participants") or [{}])[0].get("athlete", {}).get("id")
        if who is None or c.get("x") is None or c["x"] < 0:
            continue
        shots.append([who, teams.get(p.get("team", {}).get("id")), c["x"], c["y"], int(bool(p.get("scoringPlay"))),
                      int(p.get("pointsAttempted") == 3), p["type"]["text"]])
    from datetime import datetime
    from zoneinfo import ZoneInfo
    et_date = datetime.fromisoformat(comp["date"].replace("Z", "+00:00")).astimezone(ZoneInfo("America/New_York")).date().isoformat()
    out = {"date": et_date, "teams": teams, "athletes": athletes, "fouls": fouls, "shots": shots}
    CACHE.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out), encoding="utf-8")
    return out


def main():
    sys.stdout.reconfigure(errors="replace")
    t0 = time.time()
    lines = pd.read_parquet(config.DATA_DIR / "sim" / "lines_2026-27.parquet")
    ids = lines[lines.completed & (lines.season_type.isin(["reg", "post", "playin"]))].espn_id.astype(str).tolist()
    with ThreadPoolExecutor(6) as ex:
        games = [g for g in ex.map(fetch_game, ids) if g]
    board = json.loads(BOARD.read_text(encoding="utf-8"))
    by_name = {(_key(p["n"]), p["t"]): pid for pid, p in board["players"].items()}
    by_name_only = {}
    for pid, p in board["players"].items():
        by_name_only.setdefault(_key(p["n"]), []).append(pid)
    types, tidx = [], {}
    espn_id = {}
    players, fouls, defense = {}, {}, {}
    unmatched = set()
    for g in games:
        d = g["date"]
        two = list(g["teams"].values())

        def pid_of(aid):
            name, tm = g["athletes"].get(aid, (None, None))
            if not name:
                return None
            pid = by_name.get((_key(name), tm))
            if pid is None and len(by_name_only.get(_key(name), [])) == 1:
                pid = by_name_only[_key(name)][0]          # traded since: same name, one match
            if pid is None:
                unmatched.add(name)
            else:
                espn_id[pid] = aid
            return pid
        for aid, n in g["fouls"].items():
            pid = pid_of(aid)
            if pid:
                fouls.setdefault(pid, {})[d] = n
        for aid, tm, x, y, made, three, typ in g["shots"]:
            opp = next((t for t in two if t != tm), None)
            z = zone(x, y, three)
            dz = defense.setdefault(opp, {}).setdefault(z, [0, 0])
            dz[0] += made
            dz[1] += 1
            pid = pid_of(aid)
            if pid is None:
                continue
            if typ not in tidx:
                tidx[typ] = len(types)
                types.append(typ)
            players.setdefault(pid, []).append([d, opp, round(x, 1), round(y, 1), made, three, tidx[typ]])
    out = {"updated": time.strftime("%Y-%m-%d"), "games": len(games), "types": types,
           "players": players, "fouls": fouls, "defense": defense, "espn_id": espn_id}
    OUT.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    n = sum(len(v) for v in players.values())
    print(f"ESPN shots: {len(games)} games, {n:,} shots for {len(players)} board players, "
          f"{len(unmatched)} names unmatched -> {OUT.name} ({OUT.stat().st_size / 1e6:.1f} MB) in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
