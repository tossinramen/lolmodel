"""Show today's (and near-term) League of Legends games on Kalshi, with the
per-team markets and current prices. Read-only, no orders.

    python bot/list_games.py           # next 48h (incl. all of today, UTC)
    python bot/list_games.py 24        # next 24h
"""
import os
import sys

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

sys.path.insert(0, os.path.dirname(__file__))
from kalshi_client import KalshiClient, KalshiError  # noqa: E402
from matcher import price_cents  # noqa: E402

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:
    ET = None


def cents(v):
    return f"{v}c" if v is not None else "—"


def implied(mkt):
    """Rough implied win% from the yes side: mid of bid/ask, else last."""
    bid, ask = price_cents(mkt, "yes_bid"), price_cents(mkt, "yes_ask")
    if bid is not None and ask is not None:
        return (bid + ask) / 2
    return price_cents(mkt, "last_price")


def main():
    within = int(sys.argv[1]) if len(sys.argv) > 1 else 48
    try:
        client = KalshiClient()
    except Exception as e:
        print(f"[FAIL] {e}\n   -> fill in .env (see .env.example)")
        return 1

    try:
        slate = client.lol_slate(within_hours=within)
    except KalshiError as e:
        print(f"[FAIL] Kalshi {e.status}: {e.body}")
        return 1

    if not slate:
        print(f"No LoL games found in the next {within}h. Markets may not be "
              f"listed yet, or none are scheduled.")
        return 0

    print(f"League of Legends games on Kalshi — next {within}h "
          f"({len(slate)} games). Times UTC"
          + (" / ET" if ET else "") + ". 'yes' price = that team wins.\n")

    for start, et in slate:
        when = start.strftime("%a %b %d  %H:%M UTC")
        if ET:
            when += "  (" + start.astimezone(ET).strftime("%H:%M ET") + ")"
        try:
            mkts = client.event_markets(et)
        except Exception as e:
            print(f"  {when}   {et}   [markets error: {e}]")
            continue
        teams = " vs ".join(m.get("yes_sub_title", "?") for m in mkts) or "?"
        status = mkts[0].get("status") if mkts else "?"
        print(f"  {when}   {teams}   [{status}]")
        print(f"      event: {et}")
        for m in mkts:
            p = implied(m)
            pstr = f"~{p:.0f}% implied" if p is not None else "no quotes yet"
            print(f"        {m.get('ticker'):<34} {m.get('yes_sub_title',''):<22}"
                  f" yes bid {cents(price_cents(m, 'yes_bid'))}"
                  f" / ask {cents(price_cents(m, 'yes_ask'))}   {pstr}")
        print()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
