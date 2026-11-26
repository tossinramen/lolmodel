"""One-off: post the NBA Top 5 day-by-day history (table + chart) to the Discord picks channel as the bet-tracker bot.

    python nba/post_history.py --dry-run    # print what would be posted, save the chart, send nothing
    python nba/post_history.py              # post it

Same numbers as bet-tracker's daily tracker: 1u flat per pick at the logged price, win = (decimal - 1)u,
loss = -1u, push (player left before the 2nd half and the pick lost) = 0u; voids drop out and the next pick counts.
Token: DISCORD_TOKEN from ../bet-tracker/.env (never printed). Channel: the picks channel (post_top20.py default).
"""
import argparse
import io
import json
import sys
import urllib.request
import uuid
from datetime import date
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
matplotlib.rcParams["text.parse_math"] = False
from matplotlib.figure import Figure  # noqa: E402
from matplotlib.ticker import FuncFormatter  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from post_top20 import API, config, load_log  # noqa: E402

TOP = 5


def decimal(o):
    return 1 + (o / 100 if o > 0 else 100 / -o) if o else 1.91


def history(log, before=None):
    rows, total = [], 0.0
    for day, rec in sorted(log["days"].items()):
        if rec.get("invalid") or (before and day >= before):
            continue
        xs = [x for x in rec["picks"] if x.get("result") != "V"][:TOP]
        if not xs or any(x.get("result") not in ("W", "L", "P") for x in xs):
            continue
        u = sum(decimal(x.get("o")) - 1 if x["result"] == "W" else -1.0 if x["result"] == "L" else 0.0 for x in xs)
        total += u
        rows.append({"day": day, "w": sum(x["result"] == "W" for x in xs), "l": sum(x["result"] == "L" for x in xs),
                     "p": sum(x["result"] == "P" for x in xs), "units": u, "total": total})
    return rows


def chart(rows):
    surf, ink, ink2, muted, grid, up, down = "#1a1a19", "#f0efec", "#c3c2b7", "#898781", "#2c2c2a", "#3987e5", "#d95926"
    fig = Figure(figsize=(10, 5.6), dpi=130, facecolor=surf)
    gs = fig.add_gridspec(2, 1, height_ratios=[1.6, 1], hspace=0.12)
    ax, bx = fig.add_subplot(gs[0]), fig.add_subplot(gs[1])
    x = list(range(len(rows)))
    tot, du = [r["total"] for r in rows], [r["units"] for r in rows]
    ax.plot(x, tot, color=up, lw=2.2)
    ax.fill_between(x, tot, 0, color=up, alpha=0.12, linewidth=0)
    ax.plot([x[-1]], [tot[-1]], "o", ms=7, color=up, mec=surf, mew=2)
    ax.annotate(f"{tot[-1]:+.1f}u", (x[-1], tot[-1]), xytext=(8, 0), textcoords="offset points", va="center",
                color=ink, fontsize=11, fontweight="bold")
    bx.bar(x, du, color=[up if u >= 0 else down for u in du], width=0.72)
    for a in (ax, bx):
        a.set_facecolor(surf)
        a.set_axisbelow(True)
        a.axhline(0, color=muted, lw=0.8)
        for s in ("top", "right", "left"):
            a.spines[s].set_visible(False)
        a.spines["bottom"].set_color(grid)
        a.grid(axis="y", color=grid, lw=0.8)
        a.tick_params(colors=muted, labelsize=8.5, length=0)
        a.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:+.0f}u"))
        a.set_xlim(-0.6, len(rows) - 0.4 + (1.6 if a is ax else 0))
    ax.set_xticks([])
    bx.set_xticks(x)
    bx.set_xticklabels([date.fromisoformat(r["day"]).strftime("%m/%d") for r in rows], rotation=60, ha="right",
                       fontsize=7.5)
    ax.set_title("Season total (units)", loc="left", color=ink2, fontsize=10)
    bx.set_title("Each night (units)", loc="left", color=ink2, fontsize=10)
    fig.suptitle("NBA Top 5 Sims | 1u per pick", x=0.125, ha="left", color=ink, fontsize=13, fontweight="bold")
    buf = io.BytesIO()
    fig.savefig(buf, format="png", facecolor=surf)
    return buf.getvalue()


def table(rows):
    rec = lambda r: f"{r['w']}-{r['l']}" + (f"-{r['p']}" if r["p"] else "")  # noqa: E731
    lines = [f"{'Night':<6}{'Rec':<7}{'Units':>7}{'Total':>8}"]
    for r in rows:
        lines.append(f"{date.fromisoformat(r['day']):%m/%d} {rec(r):<7}{r['units']:>+7.2f}{r['total']:>+8.2f}")
    return "```\n" + "\n".join(lines) + "\n```"


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    rows = history(load_log(False))
    w, l, p = (sum(r[k] for r in rows) for k in ("w", "l", "p"))
    embed = {"title": "NBA Top 5 Sims | season so far",
             "description": table(rows)[:4096],
             "color": 0x3987E5,
             "fields": [{"name": "Season total", "value": f"**{w}-{l}-{p}** ({w / max(w + l, 1):.1%}), "
                                                           f"**{rows[-1]['total']:+.2f}u** over {len(rows)} nights "
                                                           f"({sum(r['units'] > 0 for r in rows)} up)"}],
             "image": {"url": "attachment://nba_top5_history.png"},
             "footer": {"text": "1u flat per pick at the posted price | record is W-L-push; a player who leaves "
                                "before the 2nd half and would have lost is a push (0u)"}}
    png = chart(rows)
    if args.dry_run:
        out = Path(__file__).resolve().parent / "data" / "nba_top5_history.png"
        out.write_bytes(png)
        print(embed["title"] + "\n" + embed["description"] + "\n" + embed["fields"][0]["value"] + f"\n[chart saved to {out}]")
        return
    token, channel = config()
    if not token:
        sys.exit("no DISCORD_TOKEN found")
    boundary = uuid.uuid4().hex
    payload = json.dumps({"embeds": [embed], "attachments": [{"id": 0, "filename": "nba_top5_history.png"}]})
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"payload_json\"\r\n"
            f"Content-Type: application/json\r\n\r\n{payload}\r\n"
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"files[0]\"; filename=\"nba_top5_history.png\"\r\n"
            f"Content-Type: image/png\r\n\r\n").encode() + png + f"\r\n--{boundary}--\r\n".encode()
    req = urllib.request.Request(f"{API}/channels/{channel}/messages", data=body, method="POST",
                                 headers={"Authorization": f"Bot {token}", "User-Agent": "DiscordBot (lolmodel, 1.0)",
                                          "Content-Type": f"multipart/form-data; boundary={boundary}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        print("posted:", json.loads(r.read())["id"])


if __name__ == "__main__":
    main()
