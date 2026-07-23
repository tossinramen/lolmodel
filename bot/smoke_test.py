"""Smoke test for the Kalshi client. Proves that:
  1. the client can reach the exchange (public status),
  2. your API key + RSA signing actually authenticate (reads your balance),
  3. League of Legends markets are visible and shaped as we expect.

Run from the repo root, with a filled-in .env:
    python bot/smoke_test.py

No orders are placed. Read-only.
"""
import os
import sys

# load .env if python-dotenv is available; harmless if not
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

sys.path.insert(0, os.path.dirname(__file__))
from kalshi_client import KalshiClient, KalshiError, LOL_SERIES  # noqa: E402


def main():
    try:
        client = KalshiClient()
    except Exception as e:
        print(f"[FAIL] could not build client: {e}")
        print("       -> fill in .env (see .env.example) and save your key .pem")
        return 1

    base = client.base_url
    print(f"Using base URL: {base}")
    print(f"Key id: {client.key_id[:8]}… (private key loaded from env/file)\n")

    # 1) public status
    try:
        st = client.get_exchange_status()
        print(f"[ OK ] exchange status: {st}")
    except Exception as e:
        print(f"[FAIL] exchange status: {e}")
        return 1

    # 2) authenticated call — the real signing test
    try:
        bal = client.get_balance()
        cents = bal.get("balance", bal)
        print(f"[ OK ] AUTH WORKS — portfolio balance: {bal}")
        if isinstance(cents, int):
            print(f"       (~${cents/100:,.2f})")
    except KalshiError as e:
        print(f"[FAIL] auth/balance returned {e.status}: {e.body}")
        if e.status in (401, 403):
            print("       -> signing rejected. Check the key id matches the .pem,")
            print("          that KALSHI_API_BASE matches where the key was created")
            print("          (demo key -> demo base), and your clock is correct.")
        return 1
    except Exception as e:
        print(f"[FAIL] balance: {e}")
        return 1

    # 3) LoL markets visible? (today's slate)
    try:
        slate = client.lol_slate(within_hours=48)
        print(f"\n[ OK ] {len(slate)} League of Legends games in the next 48h "
              f"(series {LOL_SERIES}):")
        for start, et in slate[:6]:
            mkts = client.event_markets(et)
            teams = " vs ".join(m.get("yes_sub_title", "?") for m in mkts) or "?"
            when = start.strftime("%b %d %H:%M UTC")
            print(f"       {when}  {teams}  ({len(mkts)} markets)")
        if not slate:
            print("       (none in the next 48h — try `python bot/list_games.py 168`)")
        else:
            print("       -> full slate + prices:  python bot/list_games.py")
    except Exception as e:
        print(f"[warn] could not list LoL games: {e}")

    print("\n[DONE] If AUTH WORKS printed above, your credentials are wired correctly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
