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
# Top Picks rules (Dec 2026, from the Oct 21 - Nov 30 replay; Top 5 +18.9u -> about +26u):
H2H_RED = 0.35       # skip an over when the player went over this line in <= 35% of his games vs this opponent
BIG_DOG = 10.0       # an over for a player whose team is a 10+ point underdog goes to the bottom (blowout risk)
# Ranking (Dec 2 2026): blended win chance = sims + the price's no-vig chance (weights in toppicks_blend.json, fit on the
# replayed Oct 21 - Dec 1 boards), ranked by chance x decimal odds - 1. Walk-forward replay: Top 5 +9.3u -> +20.9u,
# Top 10 +7.7u -> +19.9u vs ranking by the sims alone. The sims alone over-reach (overs' median 10.2 vs 8.5 actual).
# v3 (Dec 8 2026), from the 818 graded Top 20 picks Oct 21 - Dec 7; each lost in both halves of the season:
SKIP_CATS = {"ra"}                   # REB+AST: 54-54, -11.5u (55% then 44%)
SKIP_OVER_CATS = {"pra"}             # PTS+REB+AST overs: 15-17, -4.1u (unders stay: 48-29, +8.5u)
SHAKY_MIN = (0.0, 25.0)              # overs for players averaging under 25 min (last 10): 62-63, -13.7u, lost both halves (25+: 92-59, +11.0u)
BLEND = json.loads((config.ROOT / "nbasim" / "toppicks_blend.json").read_text(encoding="utf-8"))


def _logit(p):
    import math
    p = min(max(p, 0.02), 0.98)
    return math.log(p / (1 - p))


def _dec(o):
    return 1 + (o / 100 if o > 0 else 100 / -o)


def blended(p_sim, p_price):
    import math
    z = BLEND["sim"] * _logit(p_sim) + BLEND["price"] * _logit(p_price) + BLEND["const"]
    return 1 / (1 + math.exp(-z))


def _team_spreads(date):
    """{team: spread for that team (+ = favoured)} for `date`, from the ESPN lines the update just pulled."""
    import pandas as pd
    path = data.CACHE / f"lines_{data.CURRENT}.parquet"
    if not path.exists():
        return {}
    L = pd.read_parquet(path)
    out = {}
    for r in L[(L.date == date) & L.home_line.notna()].itertuples():
        out[r.home], out[r.away] = -float(r.home_line), float(r.home_line)
    return out


def _over_rate_vs(board, pid, cat, line, opp, date):
    """(share of his earlier games vs `opp` that went over `line`, games), from the board's game logs."""
    if not board or not opp:
        return None, 0
    I = {f: i + 6 for i, f in enumerate(board["meta"]["stat_fields"])}
    parts = {"pts": ["pts"], "reb": ["reb"], "ast": ["ast"], "pr": ["pts", "reb"], "pa": ["pts", "ast"],
             "ra": ["reb", "ast"], "pra": ["pts", "reb", "ast"]}[cat]
    vals = [sum(g[I[f]] for f in parts) for g in board["logs"].get(str(pid), []) if g[1] == opp and g[0] < date]
    return (sum(v > line for v in vals) / len(vals), len(vals)) if vals else (None, 0)


def _avg_minutes(board, pid, date, n=10):
    if not board:
        return None
    i = {f: k + 6 for k, f in enumerate(board["meta"]["stat_fields"])}["min"]
    mins = [g[i] for g in board["logs"].get(str(pid), []) if g[0] < date][:n]
    return sum(mins) / len(mins) if mins else None


def picks_for(games, props, date, board=None):
    """Ranked picks for one date. games: sims "games" (players with props); props: board.json props;
    board: the whole board.json (for head-to-head logs) - without it the H2H rule is skipped."""
    spreads = _team_spreads(date)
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
        if not r["game"].startswith(date) or not r.get("main") or r["cat"] not in CATS or r["cat"] in SKIP_CATS:
            continue
        o = sim.get((str(r["pid"]), r["cat"], r["line"]))
        if o is None:
            continue
        side = "over" if o["over"] >= 0.5 else "under"
        books = [b for b in r.get("books", []) if b.get("b") in ("FD", "DK")]
        prices = [b[side[0]] for b in books if b.get(side[0]) is not None]
        if not prices:
            continue
        bo = max([b["o"] for b in books if b.get("o") is not None], default=None)
        bu = max([b["u"] for b in books if b.get("u") is not None], default=None)
        if bo is not None and bu is not None:
            imp_over = (1 / _dec(bo)) / (1 / _dec(bo) + 1 / _dec(bu))      # no-vig
        else:
            imp_over = (1 / _dec(bo)) * 0.955 if bo is not None else 1 - (1 / _dec(bu)) * 0.955
        p_side = o["over"] if side == "over" else 1 - o["over"]
        pb = blended(p_side, imp_over if side == "over" else 1 - imp_over)
        ev = pb * _dec(max(prices)) - 1
        pid = str(r["pid"])
        n, t = who.get(pid, (pid, ""))
        h_rate, h_n = _over_rate_vs(board, pid, r["cat"], r["line"], r.get("opp"), date)
        if side == "over" and h_rate is not None and h_rate <= H2H_RED:
            continue                                  # he usually goes under vs this team: skip the over
        if side == "over" and r["cat"] in SKIP_OVER_CATS:
            continue
        am = _avg_minutes(board, pid, date)
        if side == "over" and am is not None and SHAKY_MIN[0] <= am < SHAKY_MIN[1]:
            continue                                  # shaky role: one minutes cut and the over is dead
        spread = spreads.get(t)
        flags = ["big_dog"] if side == "over" and spread is not None and spread <= -BIG_DOG else []
        rows.append({"pid": pid, "n": n, "t": t, "gid": r["game"], "cat": r["cat"], "line": r["line"], "side": side,
                     "p": round(o["over"] if side == "over" else 1 - o["over"], 4), "med": o.get("med"),
                     "o": max(prices), "spread": spread,
                     "h2h": None if h_rate is None else round(h_rate if side == "over" else 1 - h_rate, 3), "h2h_n": h_n,
                     "flags": flags, "pb": round(pb, 4), "ev": round(ev, 4)})
    rows.sort(key=lambda x: (bool(x["flags"]), -x["ev"]))   # best blended value first; flagged picks go last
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


def log_picks(games, props, tipoffs, made=None, board=None):
    """Record each date's picks; a date already under way keeps the list it had at its first tip-off."""
    now = datetime.now(timezone.utc)
    j = _read()
    for d in sorted({g["date"] for g in games}):
        if any(t <= now for gid, t in tipoffs.items() if gid.startswith(d)):
            continue
        picks = picks_for(games, props, d, board)
        if picks:
            j["days"][d] = {"made": made or datetime.now(config.ET).strftime("%Y-%m-%d %I:%M %p ET"), "picks": picks,
                            "rules": "toppicks-v3"}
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
        picks = picks_for(sims["games"], board["props"], d, board)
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
