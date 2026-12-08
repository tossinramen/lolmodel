"""Rank the day's main-line NBA props by blended expected value, one per player.

The site shows the v2 Top 20 and the first two v3 singles. The sealed log
freezes at the first tip-off. Cards are graded from box scores at the listed
prices. DNPs are void and exact ties push.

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
TOP = 20
CARD_SIZE = 10
TOP_TWO = 2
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


def picks_for(games, props, date, board=None, *, h2h_cutoff=H2H_RED, version="v3"):
    return rank_picks(candidates_for(games, props, date, board, h2h_cutoff=h2h_cutoff, version=version))


def candidates_for(games, props, date, board=None, *, h2h_cutoff=H2H_RED, version="v3"):
    """Ranked picks for one date. games: sims "games" (players with props); props: board.json props;
    board: the whole board.json (for head-to-head logs) - without it the H2H rule is skipped."""
    if version not in ("v2", "v3"):
        raise ValueError(f"Unknown Top Picks version {version!r}")
    v3 = version == "v3"
    sim, who, spreads = {}, {}, {}
    for g in games:
        if g["date"] != date:
            continue
        gid = g["id"]
        spread = (g.get("market") or {}).get("spread")
        if spread is not None:
            spreads[gid, g["home"]] = spread
            spreads[gid, g["away"]] = -spread
        for p in g["players"]:
            # a player the sims don't expect to play (out / doubtful / outside the rotation) has
            # meaningless lines - his sims are mostly zeros, so every under reads ~100% (11/14 Klay)
            if p.get("plays", 1.0) < 0.9:
                continue
            who[gid, str(p["pid"])] = (p["n"], p["t"])
            for o in p["props"]:
                sim[gid, str(p["pid"]), o["cat"], o["line"]] = o
    rows = []
    for r in props:
        if not r["game"].startswith(date) or not r.get("main") or r["cat"] not in CATS or (v3 and r["cat"] in SKIP_CATS):
            continue
        gid, pid = r["game"], str(r["pid"])
        o = sim.get((gid, pid, r["cat"], r["line"]))
        if o is None:
            continue
        push = o.get("push", 0)
        if push >= 1:
            continue
        p_over = min(o["over"] / (1 - push), 1)
        side = "over" if p_over >= 0.5 else "under"
        books = [b for b in r.get("books", []) if b.get("b") in ("FD", "DK")]
        prices = [(b[side[0]], b["b"]) for b in books if b.get(side[0])]
        if not prices:
            continue
        price, book = max(prices)
        bo = max([b["o"] for b in books if b.get("o")], default=None)
        bu = max([b["u"] for b in books if b.get("u")], default=None)
        if bo is not None and bu is not None:
            imp_over = (1 / _dec(bo)) / (1 / _dec(bo) + 1 / _dec(bu))      # no-vig
        else:
            imp_over = (1 / _dec(bo)) * 0.955 if bo is not None else 1 - (1 / _dec(bu)) * 0.955
        p_side = p_over if side == "over" else 1 - p_over
        pb = blended(p_side, imp_over if side == "over" else 1 - imp_over)
        ev = (1 - push) * (pb * _dec(price) - 1)
        n, t = who[gid, pid]
        h_rate, h_n = _over_rate_vs(board, pid, r["cat"], r["line"], r.get("opp"), date)
        if side == "over" and h2h_cutoff is not None and h_rate is not None and h_rate <= h2h_cutoff:
            continue                                  # he usually goes under vs this team: skip the over
        if side == "over" and v3:
            if r["cat"] in SKIP_OVER_CATS:
                continue
            am = _avg_minutes(board, pid, date)
            if am is not None and SHAKY_MIN[0] <= am < SHAKY_MIN[1]:
                continue
        spread = spreads.get((gid, t))
        flags = ["big_dog"] if side == "over" and spread is not None and spread <= -BIG_DOG else []
        rows.append({"pid": pid, "n": n, "t": t, "gid": r["game"], "cat": r["cat"], "line": r["line"], "side": side,
                     "p": round(p_side, 4), "med": o.get("med"),
                     "o": price, "book": book, "spread": spread,
                     "h2h": None if h_rate is None else round(h_rate if side == "over" else 1 - h_rate, 3), "h2h_n": h_n,
                     "flags": flags, "pb": round(pb, 4), "ev": round(ev, 4)})
    return rows


def rank_picks(rows):
    rows = sorted(rows, key=lambda x: (bool(x["flags"]), -x["ev"]))
    seen, out = set(), []
    for x in rows:
        if x["pid"] not in seen:
            seen.add(x["pid"])
            out.append(x)
        if len(out) == TOP:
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
    from .seal import password, seal_bytes

    j["days"] = dict(sorted(j["days"].items()))
    tmp = LOG_JSON.with_suffix(".tmp")
    raw = json.dumps(j, separators=(",", ":")).encode()
    tmp.write_text(json.dumps(seal_bytes(raw, password()), separators=(",", ":")), encoding="utf-8")
    tmp.replace(LOG_JSON)


def log_picks(games, props, tipoffs, made=None, board=None):
    """Record each date's picks; a date already under way keeps the list it had at its first tip-off."""
    now = datetime.now(timezone.utc)
    j = _read()
    priced = {p["game"].split("_", 1)[0] for p in props if p.get("main")}
    for d in sorted({g["date"] for g in games}):
        tips = [t for gid, t in tipoffs.items() if gid.startswith(d + "_")]
        if d not in priced or not tips or min(tips) <= now:
            continue
        ranked = picks_for(games, props, d, board)
        v2 = picks_for(games, props, d, board, version="v2")
        picks = [p for p in ranked if p["ev"] > 0][:CARD_SIZE]
        j["days"][d] = {"made": made or now.astimezone(config.ET).strftime("%Y-%m-%d %I:%M %p ET"),
                        "asof": now.isoformat(), "picks": picks, "shadow": ranked, "v2": v2,
                        "rules": "toppicks-v3", "limit": CARD_SIZE}
    _write(j)
    return j


def box_result(actual, line, side):
    """Comparable box-score settlement without sportsbook-specific injury exceptions."""
    if actual is None:
        return "V"
    if actual == line:
        return "P"
    return "W" if (actual > line) == (side == "over") else "L"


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
        for x in rec["picks"] + rec.get("shadow", []) + rec.get("v2", []):
            d, away, home = x["gid"].split("_")
            if (d, away) not in final or (d, home) not in final:
                continue
            b = box.get((d, x["pid"]))
            actual = int(b[x["cat"]]) if b is not None and b["min"] > 0 else None
            result = box_result(actual, x["line"], x["side"])
            if x.get("result") != result or x.get("actual") != actual:
                if x.get("result") and x["result"] != result:
                    x.setdefault("legacy_result", x["result"])
                if x.get("note", "").startswith("left before the 2nd half"):
                    x.pop("note")
                if actual is None:
                    x.pop("actual", None)
                else:
                    x["actual"] = actual
                x["result"] = result
                changed = True
        done = all(x.get("result") for x in counted(rec))
        if rec.get("done") != done:
            rec["done"] = done
            changed = True
    if changed:
        _write(j)
    return j


def counted(rec):
    """The exact published card, including any picks that later voided."""
    return rec["picks"][:rec.get("limit", TOP)]


def site_cards(rec):
    """Ranked singles shown on the site for a slate captured with both versions."""
    if "v2" not in rec:
        return {}
    return {"v2 Top 20": rec["v2"], "v3 Top 2": rec["shadow"][:TOP_TWO]}


# ------------------------------------------------------------------ backfill from git
def _git(*a):
    root = config.ROOT.parent
    git_dir = root / ".git"
    repo = [f"--git-dir={git_dir}", f"--work-tree={root}"] if git_dir.is_dir() else ["-C", str(root)]
    return subprocess.check_output(["git", *repo, *a])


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
        if d >= today or (d in j["days"] and not j["days"][d].get("backfill")):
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
