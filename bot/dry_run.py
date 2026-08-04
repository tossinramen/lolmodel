"""Dry-run trading loop: find edges on Kalshi's LoL slate and LOG the orders it
WOULD place. It never calls place_order — there is no code path here that can.

    python bot/dry_run.py                 # one pass, print + record
    python bot/dry_run.py --loop          # every BOT_POLL_SECONDS (default 300)
    python bot/dry_run.py --show-skips    # also explain the games it passed on
    python bot/dry_run.py --ledger        # print the ledger and exit

Proposals land in bot/proposed_trades.json, keyed by market ticker + side, so a
repeating loop updates a proposal in place instead of stacking duplicates —
the same duplicate-prevention the live executor will need later.

Ledger entries are advisory records, not positions. Nothing is filled, and no
money (not even demo money) moves.
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import time

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kalshi_client import KalshiClient, KalshiError  # noqa: E402
from matcher import (BANKROLL, KELLY_FRACTION, MIN_EDGE, MODEL_API_BASE,  # noqa: E402
                     UNSHRINK, ModelAPI, propose_orders)
from poly_odds import PolyOddsProvider  # noqa: E402
from lolesports_schedule import build_kalshi_schedule_matches  # noqa: E402

LEDGER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "proposed_trades.json")
POLL_SECONDS = int(os.environ.get("BOT_POLL_SECONDS", 300))
WITHIN_HOURS = int(os.environ.get("BOT_WITHIN_HOURS", 48))


def now_iso():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")


def load_ledger():
    if not os.path.exists(LEDGER_PATH):
        return {"proposals": {}, "updated": None}
    try:
        with open(LEDGER_PATH) as f:
            db = json.load(f)
        db.setdefault("proposals", {})
        return db
    except Exception as e:
        print(f"  ! ledger unreadable ({e}); starting a fresh one")
        return {"proposals": {}, "updated": None}


def save_ledger(db):
    db["updated"] = now_iso()
    tmp = LEDGER_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(db, f, indent=2)
    os.replace(tmp, LEDGER_PATH)   # atomic: a crash mid-write can't corrupt it


def record(db, proposal):
    """Upsert one proposal. Returns 'new' or 'updated'."""
    key = f"{proposal['ticker']}|{proposal['side']}"
    existing = db["proposals"].get(key)
    entry = dict(proposal)
    entry["last_seen"] = now_iso()
    entry["dry_run"] = True
    if existing:
        entry["first_seen"] = existing.get("first_seen", entry["last_seen"])
        entry["times_seen"] = existing.get("times_seen", 1) + 1
        db["proposals"][key] = entry
        return "updated"
    entry["first_seen"] = entry["last_seen"]
    entry["times_seen"] = 1
    db["proposals"][key] = entry
    return "new"


def fmt(p):
    verb = "GHOST" if p.get("action") == "ghost" else "BUY"
    source = p.get("source", "kalshi").upper()
    count = p["count"] if p["count"] else "-"
    return (f"{verb} {str(count):>4} {p['side'].upper():<3} @ {p['limit_price_cents']:>2}c  "
            f"{p['ticker']:<34} {p['team']:<18} "
            f"{source:<10} model {p['p_win']:.1%}  edge {p['edge']:+.1%}  "
            f"{p['units']:.2f}u  ${p['cost']:.2f} risked")


def one_pass(client, model, db, show_skips=False, odds_provider=None,
             schedule_matches=None, schedule_required=False):
    proposals = propose_orders(client, model, within_hours=WITHIN_HOURS,
                               include_skips=show_skips,
                               odds_provider=odds_provider,
                               schedule_matches=schedule_matches,
                               schedule_required=schedule_required)
    orders = [p for p in proposals if "skip" not in p]
    skips = [p for p in proposals if "skip" in p]

    print(f"[{now_iso()}] scanned next {WITHIN_HOURS}h — "
          f"{len(orders)} proposed, {len(skips)} skipped")

    for p in sorted(orders, key=lambda x: -x["edge"]):
        state = record(db, p)
        print(f"  [DRY-RUN {state:<7}] {fmt(p)}")
    for s in skips:
        teams = " vs ".join(s.get("kalshi_teams") or []) or s["event_ticker"]
        print(f"  [skip] {teams}: {s['skip']}")

    if orders:
        save_ledger(db)
        risked = sum(p["cost"] for p in orders)
        print(f"  would have risked ${risked:.2f} of ${BANKROLL:.0f} bankroll "
              f"this pass — NO ORDERS PLACED")
    return len(orders)


def print_ledger(db):
    props = db.get("proposals", {})
    if not props:
        print("Ledger is empty — run a pass first.")
        return
    print(f"{len(props)} proposals (updated {db.get('updated')}):\n")
    for entry in sorted(props.values(), key=lambda e: e.get("last_seen", ""), reverse=True):
        print(f"  {entry.get('first_seen','?')[:16]}  {fmt(entry)}"
              f"   seen x{entry.get('times_seen', 1)}")


def main():
    ap = argparse.ArgumentParser(description="Kalshi LoL dry-run executor (places nothing)")
    ap.add_argument("--loop", action="store_true", help=f"repeat every {POLL_SECONDS}s")
    ap.add_argument("--show-skips", action="store_true", help="explain passed-on games")
    ap.add_argument("--ledger", action="store_true", help="print the ledger and exit")
    ap.add_argument("--no-poly-fallback", action="store_true",
                    help="do not use Polymarket odds when Kalshi has no quotes")
    ap.add_argument("--match-schedule", action="store_true",
                    help="require a successful LoLEsports schedule match")
    args = ap.parse_args()

    db = load_ledger()
    if args.ledger:
        print_ledger(db)
        return 0

    print(f"DRY RUN — no orders will be placed.\n"
          f"  model API : {MODEL_API_BASE}\n"
          f"  kalshi    : {os.environ.get('KALSHI_API_BASE', 'demo (default)')}\n"
          f"  bankroll  : ${BANKROLL:.0f}   min edge {MIN_EDGE:.1%}   "
          f"kelly x{KELLY_FRACTION}   unshrink={'on' if UNSHRINK else 'off'}\n"
          f"  fallback  : {'off' if args.no_poly_fallback else 'Polymarket for empty Kalshi books'}\n"
          f"  schedule  : {'required' if args.match_schedule else 'not required'}\n"
          f"  ledger    : {LEDGER_PATH}\n")

    try:
        client = KalshiClient()
    except Exception as e:
        print(f"[FAIL] could not build Kalshi client: {e}\n   -> check .env")
        return 1

    model = ModelAPI()
    try:
        n = len(model.teams())
        print(f"  model API reachable ({n} teams known)\n")
    except Exception as e:
        print(f"[FAIL] model API unreachable at {MODEL_API_BASE}: {e}\n"
              f"   -> run `python -m uvicorn model.serve:app --port 8000` locally,\n"
              f"      or set MODEL_API_BASE to your deployed /api URL")
        return 1

    odds_provider = None if args.no_poly_fallback else PolyOddsProvider()
    schedule_matches = None
    if args.match_schedule:
        slate = client.lol_slate(within_hours=WITHIN_HOURS)
        print("  loading LoLEsports schedule matches...")
        schedule_matches = build_kalshi_schedule_matches(client, slate)

    while True:
        try:
            one_pass(client, model, db, show_skips=args.show_skips,
                     odds_provider=odds_provider,
                     schedule_matches=schedule_matches,
                     schedule_required=args.match_schedule)
        except KalshiError as e:
            print(f"  ! Kalshi {e.status}: {e.body}")
        except Exception as e:
            print(f"  ! pass failed: {e}")
        if not args.loop:
            return 0
        print(f"  sleeping {POLL_SECONDS}s\n")
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    raise SystemExit(main())
