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

    # 3) LoL markets visible?
    try:
        evs = client.list_lol_events(status="open", limit=5).get("events", [])
        print(f"\n[ OK ] {len(evs)} open League of Legends events "
              f"(series {LOL_SERIES}):")
        for ev in evs[:5]:
            et = ev.get("event_ticker")
            det = client.get_event(et).get("markets", [])
            names = ", ".join(m.get("ticker", "?") for m in det[:4])
            print(f"       {et}  ->  {len(det)} map markets: {names}")
        if not evs:
            print("       (none open right now — try status='unopened' or check later)")
    except Exception as e:
        print(f"[warn] could not list LoL events: {e}")

    print("\n[DONE] If AUTH WORKS printed above, your credentials are wired correctly.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
