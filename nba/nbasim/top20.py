"""The day's top 20 sims: the board's Sim column, one pick per player, points/rebounds/assists only.

Rules (same as the hand-graded check in Oct 2026):
  - main lines only, and only a side some book actually prices (alt ladders are over-only);
  - pts, reb, ast and their combos (pr, pa, ra, pra) - no threes, steals, blocks;
  - each prop on the side the sims favour, ranked by the sims' chance for that side;
  - one pick per player (their highest-rated one).

Logged to lol-site/public/nba_top20.json (sealed), a day's list frozen at its first tip-off,
graded from the box scores. A player who sits is void and the next one up takes the spot, so
a graded day still counts 20 - the log keeps SPARE extra picks for that.

    python -m nbasim.top20 --grade       # grade finished days (past.py does this too)
    python -m nbasim.top20 --backfill    # rebuild earlier days from the committed sims + boards
    python -m nbasim.top20 --invalidate 2026-11-01 --reason "no injury report"   # void a day (kept, not counted)
"""
import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone

from nbaprops import config

from . import data

LOG_JSON = config.ROOT.parent / "lol-site" / "public" / "nba_top20.json"
TOP, SPARE = 20, 10
CATS = ("pts", "reb", "ast", "pr", "pa", "ra", "pra")


def picks_for(games, props, date):
    """Ranked picks for one date. games: sims "games" (players with props); props: board.json props."""
    sim, who = {}, {}
    for g in games:
        if g["date"] != date:
            continue
        for p in g["players"]:
            # a player the sims don't expect to play (out / doubtful / outside the rotation) has
            # meaningless lines - his sims are mostly zeros, so every under reads ~100% (11/14 Klay)
            if p.get("plays", 1.0) < 0.9:
                continue
            who[str(p["pid"])] = (p["n"], p["t"])
            for o in p["props"]:
                sim[(str(p["pid"]), o["cat"], o["line"])] = o
    rows = []
    for r in props:
        if not r["game"].startswith(date) or not r.get("main") or r["cat"] not in CATS:
            continue
        o = sim.get((str(r["pid"]), r["cat"], r["line"]))
        if o is None:
            continue
        side = "over" if o["over"] >= 0.5 else "under"
        prices = [b[side[0]] for b in r.get("books", []) if b.get(side[0]) is not None]
        if not prices:
            continue
        pid = str(r["pid"])
        n, t = who.get(pid, (pid, ""))
        rows.append({"pid": pid, "n": n, "t": t, "gid": r["game"], "cat": r["cat"], "line": r["line"], "side": side,
                     "p": round(o["over"] if side == "over" else 1 - o["over"], 4), "med": o.get("med"),
                     "o": max(prices)})
    rows.sort(key=lambda x: -x["p"])
    seen, out = set(), []
    for x in rows:
        if x["pid"] not in seen:
            seen.add(x["pid"])
            out.append(x)
        if len(out) == TOP + SPARE:
            break
    return out


# ------------------------------------------------------------------ log + grading
def _read():
    if not LOG_JSON.exists():
        return {"days": {}}
    j = json.loads(LOG_JSON.read_text(encoding="utf-8"))
    if j.get("sealed"):
        from .seal import unseal
        j = unseal(j)
    return j


def _write(j):
    j["days"] = dict(sorted(j["days"].items()))
    tmp = LOG_JSON.with_suffix(".tmp")
    tmp.write_text(json.dumps(j, separators=(",", ":")), encoding="utf-8")
    tmp.replace(LOG_JSON)
    from .seal import seal_file
    seal_file(LOG_JSON)


def log_picks(games, props, tipoffs, made=None):
    """Record each date's picks; a date already under way keeps the list it had at its first tip-off."""
    now = datetime.now(timezone.utc)
    j = _read()
    for d in sorted({g["date"] for g in games}):
        if any(t <= now for gid, t in tipoffs.items() if gid.startswith(d)):
            continue
        picks = picks_for(games, props, d)
        if picks:
            j["days"][d] = {"made": made or datetime.now(config.ET).strftime("%Y-%m-%d %I:%M %p ET"), "picks": picks}
    _write(j)
    return j


EARLY_MAX_MIN = 20          # only picks with this many minutes or fewer are checked for an early exit
_ESPN_ABBR = {"GSW": "GS", "NOP": "NO", "SAS": "SA", "NYK": "NY", "UTA": "UTAH", "WAS": "WSH"}
_espn_cache = {}


def _espn(url):
    import urllib.request
    if url not in _espn_cache:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        _espn_cache[url] = json.loads(urllib.request.urlopen(req, timeout=30).read())
    return _espn_cache[url]


def _name_key(n):
    import unicodedata
    n = unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode().lower().replace(".", "")
    return " ".join(w for w in n.split() if w not in ("jr", "sr", "ii", "iii", "iv"))


def _played_second_half(gid, name):
    """True/False from ESPN play-by-play (any play after halftime naming the player), None if unknown."""
    d, away, home = gid.split("_")
    sb = _espn(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={d.replace('-', '')}")
    want = {_ESPN_ABBR.get(away, away), _ESPN_ABBR.get(home, home)}
    ev = next((e for e in sb.get("events", [])
               if {c["team"]["abbreviation"] for c in e["competitions"][0]["competitors"]} == want), None)
    if ev is None:
        return None
    plays = _espn(f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary?event={ev['id']}").get("plays")
    if not plays:
        return None
    key = _name_key(name)
    return any(p.get("period", {}).get("number", 0) >= 3 and key in _name_key(p.get("text", "")) for p in plays)


def grade(P):
    """Results for days whose games are final. P: player logs (data.player_logs)."""
    j = _read()
    if not j["days"]:
        return j
    P = P[P.SEASON == data.CURRENT]
    dates = P.GAME_DATE.astype(str).str[:10].to_numpy()
    box = {}
    for d, r in zip(dates, P.itertuples()):
        v = {"pts": r.PTS, "reb": r.REB, "ast": r.AST, "min": r.MIN}
        v.update(pr=v["pts"] + v["reb"], pa=v["pts"] + v["ast"], ra=v["reb"] + v["ast"], pra=v["pts"] + v["reb"] + v["ast"])
        box[(d, str(r.PLAYER_ID))] = v
    final = set(zip(dates, P.TEAM_ABBREVIATION))
    changed = False
    for rec in j["days"].values():
        for x in rec["picks"]:
            if x.get("result"):
                if x["result"] in ("W", "L") and not x.get("early_checked"):
                    changed |= _early_exit(x, box)
                continue
            d, away, home = x["gid"].split("_")
            if (d, away) not in final or (d, home) not in final:
                continue
            b = box.get((d, x["pid"]))
            if b is None or not b["min"]:
                x["result"] = "V"
            else:
                x["actual"] = int(b[x["cat"]])
                x["result"] = "W" if (b[x["cat"]] > x["line"] if x["side"] == "over" else b[x["cat"]] < x["line"]) else "L"
                _early_exit(x, box)
            changed = True
        rec["done"] = all(x.get("result") for x in rec["picks"])
    if changed:
        _write(j)
    return j


def _early_exit(x, box):
    """Left before the second half (injury) and the pick lost -> PUSH. Returns True if x changed."""
    d = x["gid"].split("_")[0]
    b = box.get((d, x["pid"]))
    if b is None or not b["min"] or b["min"] > EARLY_MAX_MIN:
        x["early_checked"] = True
        return True
    try:
        second = _played_second_half(x["gid"], x["n"])
    except Exception:
        return False                        # ESPN unreachable: try again next run
    if second is None:
        return False
    x["early_checked"] = True
    if not second and x["result"] == "L":       # a pick that won stays a win; only a loss becomes a push
        x["result"] = "P"
        x["note"] = f"left before the 2nd half ({int(b['min'])} min) - push"
    return True


def counted(rec):
    """The day's top 20 as graded: voids drop out and the spares move up."""
    return [x for x in rec["picks"] if x.get("result") != "V"][:TOP]


# ------------------------------------------------------------------ backfill from git
def _git(*a):
    return subprocess.run(["git", "-C", str(config.ROOT.parent), *a], capture_output=True, check=True).stdout


def _snap(h, path):
    try:
        d = json.loads(_git("show", f"{h}:{path}"))
    except (subprocess.CalledProcessError, ValueError):
        return None
    if isinstance(d, dict) and d.get("sealed"):
        from .seal import unseal
        d = unseal(d)
    return d


def backfill():
    """Each past date from the last committed sims + board saved before its first tip-off."""
    commits = []
    for line in _git("log", "--format=%H %cI", "--", "lol-site/public/nba_sims.json").decode().split():
        commits.append(line)
    commits = sorted((datetime.fromisoformat(commits[i + 1]), commits[i]) for i in range(0, len(commits), 2))
    snaps, best = {}, {}
    for when, h in commits:
        sims, board = _snap(h, "lol-site/public/nba_sims.json"), _snap(h, "lol-site/public/board.json")
        if not sims or not board:
            continue
        snaps[h] = (sims, board)
        for d in {g["date"] for g in sims.get("games", [])}:
            tips = [datetime.fromisoformat(g["tipoff"]) for g in board.get("games", []) if g["date"] == d and g.get("tipoff")]
            if tips and when < min(tips):
                best[d] = (when, h)
    j = _read()
    today = datetime.now(config.ET).strftime("%Y-%m-%d")
    for d, (when, h) in sorted(best.items()):
        if d >= today:
            continue
        sims, board = snaps[h]
        picks = picks_for(sims["games"], board["props"], d)
        if picks:
            j["days"][d] = {"made": when.astimezone(config.ET).strftime("%Y-%m-%d %I:%M %p ET"), "picks": picks,
                            "backfill": True}
            print(f"  {d}: {len(picks)} picks from {h[:7]} ({when:%m-%d %H:%M})")
    _write(j)


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--backfill", action="store_true")
    ap.add_argument("--grade", action="store_true")
    ap.add_argument("--invalidate", metavar="DATE", help="settle a day as invalid: shown, but left out of the record")
    ap.add_argument("--reason", default="invalid day")
    args = ap.parse_args()
    if args.invalidate:
        j = _read()
        j["days"][args.invalidate]["invalid"] = args.reason
        _write(j)
        print(f"  {args.invalidate} settled as invalid: {args.reason}")
    if args.backfill:
        backfill()
    if args.grade or args.backfill:
        j = grade(data.player_logs([data.CURRENT]))
        tw = tn = 0
        for d, rec in j["days"].items():
            xs = [x for x in counted(rec) if x.get("result") in ("W", "L")]
            if not xs:
                continue
            if rec.get("invalid"):
                print(f"  {d}  invalid ({rec['invalid']}) - not counted")
                continue
            w = sum(x["result"] == "W" for x in xs)
            tw, tn = tw + w, tn + len(xs)
            print(f"  {d}  {w}/{len(xs)}  ({w / len(xs):.0%}, sims said {sum(x['p'] for x in xs) / len(xs):.0%})")
        if tn:
            print(f"  all  {tw}/{tn}  ({tw / tn:.1%})")


if __name__ == "__main__":
    main()
