"""Post the day's NBA prop card (top 5 highlighted) to Discord as the bet-tracker bot.

    python nba/post_top20.py              # post today's list (edits the earlier post if the picks changed)
    python nba/post_top20.py --dry-run    # print the message instead of sending it
    python nba/post_top20.py --date 2026-11-16

Run automatically by the git pre-push hook (.git/hooks/pre-push), reading nba_top20.json as COMMITTED in
HEAD, so only picks that are going to the site get posted. Uses Discord's REST API with the bot token, so
bet-tracker itself needs no changes and can keep running wherever it runs.

Token: DISCORD_TOKEN from this repo's .env, else from ../bet-tracker/.env (never printed).
Channel: NBA_DISCORD_CHANNEL in .env, else the default below.
"""
import argparse
import hashlib
import json
import os
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "nba"))
from nbasim.seal import unseal  # noqa: E402
from nbasim.top20 import counted  # noqa: E402

CHANNEL_DEFAULT = "1571908193104302131"
TOP20 = "lol-site/public/nba_top20.json"
STATE = ROOT / "nba" / "data" / "discord_posted.json"       # {date: {"hash", "message_id"}}, gitignored
API = "https://discord.com/api/v10"
CAT = {"pts": "PTS", "reb": "REB", "ast": "AST", "pr": "PTS+REB", "pa": "PTS+AST", "ra": "REB+AST",
       "pra": "PTS+REB+AST"}
ET = ZoneInfo("America/New_York")


def read_env(path):
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    return out


def config():
    env = read_env(ROOT / ".env")
    token = env.get("DISCORD_TOKEN") or read_env(ROOT.parent / "bet-tracker" / ".env").get("DISCORD_TOKEN", "")
    return token, env.get("NBA_DISCORD_CHANNEL", CHANNEL_DEFAULT)


def load_log(from_git):
    if from_git:
        raw = subprocess.run(["git", "-C", str(ROOT), "show", f"HEAD:{TOP20}"], capture_output=True, check=True).stdout
        j = json.loads(raw)
    else:
        j = json.loads((ROOT / TOP20).read_text(encoding="utf-8"))
    return unseal(j) if j.get("sealed") else j


def decimal(o):
    return None if not o else 1 + (o / 100 if o > 0 else 100 / -o)


def record(log, before, limit):
    """Track the first five picks and the full published card at the posted odds."""
    out = {n: [0, 0, 0.0] for n in (5, limit)}
    last = None
    for d, rec in sorted(log["days"].items()):
        if d >= before or rec.get("invalid"):
            continue
        xs = counted(rec)
        if not xs or not all(x.get("result") for x in xs):
            continue
        settled = {n: [x for x in xs[:n] if x["result"] in ("W", "L")] for n in out}
        last = (d, {n: (sum(x["result"] == "W" for x in bets), sum(x["result"] == "L" for x in bets))
                    for n, bets in settled.items()})
        for n, bets in settled.items():
            for x in bets:
                win = x["result"] == "W"
                out[n][0 if win else 1] += 1
                out[n][2] += 100 * (decimal(x["o"]) - 1) if win and x.get("o") else (0 if win else -100)
    return out, last


def line(i, x):
    side = "Over" if x["side"] == "over" else "Under"
    d = decimal(x.get("o"))
    team = x.get("t", "")
    away, home = x["gid"].split("_")[1:3]
    opp = home if team == away else away
    txt = (f"{i}. {x['n']} ({team} vs {opp}) | {side} {x['line']} {CAT.get(x['cat'], x['cat'])} | "
           f"sims {100 * x['p']:.0f}%" + (f" | {d:.2f}" if d else "") + (f" {x['book']}" if x.get("book") else ""))
    return f"**{txt}**" if i <= 5 else txt


def build(log, day):
    rec = log["days"][day]
    picks = counted(rec)
    limit = rec.get("limit", 20)
    when = datetime.strptime(day, "%Y-%m-%d").strftime("%a %b %d").replace(" 0", " ")
    top5 = "\n".join(line(i + 1, x) for i, x in enumerate(picks[:5]))
    rest = "\n".join(line(i + 6, x) for i, x in enumerate(picks[5:]))
    tot, last = record(log, day, limit)
    rec_txt = "  |  ".join(
        f"Top {n}: {w}-{l} ({w / max(w + l, 1):.1%}), {'+' if p >= 0 else '-'}${abs(p):,.0f} at $100/pick"
        for n, (w, l, p) in tot.items() if w + l)
    desc = f"__**TOP 5**__\n{top5}" if picks else "No picks cleared the model's expected-return cutoff."
    if rest:
        desc += f"\n\n__**6 to {len(picks)}**__\n{rest}"
    desc += "\n\nDecimal odds include the stake. One pick per player, main lines only."
    fields = []
    if last:
        d, by_limit = last
        fields.append({"name": f"Last slate ({datetime.strptime(d, '%Y-%m-%d'):%b %d})".replace(" 0", " "),
                       "value": "  |  ".join(f"Top {n}: {w}-{l}" for n, (w, l) in by_limit.items()), "inline": False})
    if rec_txt:
        fields.append({"name": "Season record", "value": rec_txt, "inline": False})
    return {"embeds": [{"title": f"NBA Top {limit} Picks | {when}", "description": desc[:4096], "color": 0xF0A030,
                        "fields": fields, "footer": {"text": f"Picked {rec.get('made', '')} | 5,000 sims per game"}}]}


def discord(method, path, token, body=None):
    req = urllib.request.Request(f"{API}{path}", method=method,
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bot {token}", "Content-Type": "application/json",
                                          "User-Agent": "DiscordBot (lolmodel-nba-top20, 1.0)"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"{}")


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--date", default=datetime.now(ET).strftime("%Y-%m-%d"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--from-git", action="store_true", help="read the committed file (HEAD) instead of the working copy")
    ap.add_argument("--check", action="store_true", help="only check the bot can see the channel")
    args = ap.parse_args()
    token, channel = config()
    if args.check:
        if not token:
            sys.exit("no DISCORD_TOKEN found")
        ch = discord("GET", f"/channels/{channel}", token)
        print(f"bot can see #{ch.get('name')} (guild {ch.get('guild_id')})")
        return
    log = load_log(args.from_git)
    if args.date not in log["days"]:
        print(f"top 20 post: no list for {args.date} yet - nothing sent")
        return
    msg = build(log, args.date)
    if args.dry_run:
        e = msg["embeds"][0]
        print(e["title"], "\n", e["description"], "\n", json.dumps(e["fields"], indent=1), sep="")
        return
    if not token:
        print("top 20 post: no DISCORD_TOKEN in .env or ../bet-tracker/.env - nothing sent")
        return
    digest = hashlib.sha1(json.dumps(msg, sort_keys=True).encode()).hexdigest()
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    prev = state.get(args.date)
    if prev and prev.get("hash") == digest:
        print(f"top 20 post: {args.date} already posted, unchanged")
        return
    if prev and prev.get("message_id"):
        discord("PATCH", f"/channels/{channel}/messages/{prev['message_id']}", token, msg)
        mid = prev["message_id"]
        print(f"top 20 post: {args.date} picks changed - edited the earlier message")
    else:
        mid = discord("POST", f"/channels/{channel}/messages", token, msg)["id"]
        print(f"top 20 post: sent {args.date} to Discord")
    state[args.date] = {"hash": digest, "message_id": mid}
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=1), encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as e:
        print(f"top 20 post: Discord said {e.code} {e.read()[:200]!r}")
    except Exception as e:  # never break a push or an update over a Discord post
        print(f"top 20 post failed: {e}")
