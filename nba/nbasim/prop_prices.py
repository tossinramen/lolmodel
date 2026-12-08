"""Capture and report late pre-tip quotes for the published NBA prop card.

    cd nba
    python -m nbasim.prop_prices --capture
    python -m nbasim.prop_prices
"""
import argparse
from datetime import datetime, timedelta, timezone
import json

import pandas as pd

from nbaprops import books, build, config
from . import seal, top20

ARCHIVE = config.DATA_DIR / "prop_prices"
WINDOW = timedelta(minutes=35)


def _read(path):
    return seal.unseal(json.loads(path.read_text(encoding="utf-8"))) if path.exists() else {}


def capture():
    """Keep the latest available pre-tip quotes for each game and book."""
    now = datetime.now(timezone.utc)
    date = now.astimezone(config.ET).date().isoformat()
    if not config.BOARD_JSON.exists():
        return 0
    board = json.loads(config.BOARD_JSON.read_text(encoding="utf-8"))
    tips = {g["id"]: datetime.fromisoformat(g["tipoff"]) for g in board["games"]
            if g["date"] == date and g.get("tipoff")}
    due = {gid for gid, tip in tips.items() if now < tip <= now + WINDOW}
    if not due:
        return 0
    offers = [o for o in books.fetch_all() if f"{build.et_date(o['tipoff'])}_{o['away']}_{o['home']}" in due]
    observed = datetime.now(timezone.utc)
    if not offers:
        return 0
    players = pd.DataFrame(((pid, p["n"], p["t"]) for pid, p in board["players"].items()),
                           columns=["player_id", "name", "team"])
    props, _, _ = build.build_props(offers, players, build.PlayerMatcher(players))
    by_game = {}
    for prop in props:
        gid = prop["game"]
        if observed >= tips[gid] or prop["cat"] not in top20.CATS:
            continue
        for quote in prop["books"]:
            if quote.get("o") or quote.get("u"):
                by_game.setdefault(gid, {}).setdefault(quote["b"], []).append(
                    [str(prop["pid"]), prop["cat"], prop["line"], quote.get("o"), quote.get("u")])
    if not by_game:
        return 0
    ARCHIVE.mkdir(parents=True, exist_ok=True)
    path = ARCHIVE / f"{date}.json"
    saved = _read(path)
    for gid, book_quotes in by_game.items():
        game = saved.setdefault(gid, {})
        for book, quotes in book_quotes.items():
            game[book] = {"at": observed.isoformat(), "tipoff": tips[gid].isoformat(), "quotes": quotes}
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(seal.seal_bytes(json.dumps(saved).encode(), seal.password())), encoding="utf-8")
    tmp.replace(path)
    return sum(len(book_quotes) for book_quotes in by_game.values())


def report(card=None):
    """Compare the actual offered entry price to a later quote at the same book and line."""
    published = top20._read()["days"]
    total, prices, fair, minutes = 0, [], [], []
    for path in sorted(ARCHIVE.glob("*.json")):
        rec = published.get(path.stem)
        if not rec or rec.get("invalid") or not rec.get("asof"):
            continue
        entry_time = datetime.fromisoformat(rec["asof"])
        saved = _read(path)
        picks = top20.site_cards(rec).get(card, []) if card else top20.counted(rec)
        for pick in picks:
            total += 1
            snap = saved.get(pick["gid"], {}).get(pick.get("book"))
            if not snap or datetime.fromisoformat(snap["at"]) <= entry_time:
                continue
            matched = next((q for q in snap["quotes"] if q[:3] == [pick["pid"], pick["cat"], pick["line"]]), None)
            if not matched:
                continue
            same, other = matched[3:] if pick["side"] == "over" else matched[3:][::-1]
            if same:
                entry, late = top20._dec(pick["o"]), top20._dec(same)
                prices.append(entry / late - 1)
                lead = datetime.fromisoformat(snap["tipoff"]) - datetime.fromisoformat(snap["at"])
                minutes.append(lead.total_seconds() / 60)
                if other:
                    other = top20._dec(other)
                    fair.append(entry * other / (late + other) - 1)
    if not prices:
        print(f"No matched late pre-tip quotes for {total} published picks on archived dates.")
        return
    print(f"Matched {len(prices)}/{total} picks on archived dates. {sum(m > 0 for m in prices)} beat the late price. "
          f"Mean price CLV was {sum(prices) / len(prices):+.2%}. Scrapes averaged {sum(minutes) / len(minutes):.0f} min before tip.")
    if fair:
        print(f"Mean EV at the late no-vig benchmark {sum(fair) / len(fair):+.2%} ({len(fair)} two-sided quotes).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--capture", action="store_true")
    mode.add_argument("--card", choices=("v2 Top 20", "v3 Top 2"), help="report on one website card")
    args = parser.parse_args()
    if args.capture:
        print(f"Captured {capture()} game/book boards.")
    else:
        report(args.card)
