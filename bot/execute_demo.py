"""Safe Kalshi demo executor with ghost fallback ledger.

Default behavior records what would happen. Actual Kalshi demo orders require:
  BOT_EXECUTE_DEMO_ORDERS=1
  KALSHI_API_BASE containing a Kalshi demo host

Polymarket fallback proposals are always recorded as ghost trades because they
are odds references, not executable Kalshi orders.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys

try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kalshi_client import KalshiClient, KalshiError  # noqa: E402
from matcher import MODEL_API_BASE, ModelAPI, propose_orders  # noqa: E402
from poly_odds import PolyOddsProvider  # noqa: E402
from lolesports_schedule import build_kalshi_schedule_matches  # noqa: E402

LEDGER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "execution_ledger.json")


def now_iso():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def load_ledger():
    if not os.path.exists(LEDGER_PATH):
        return {"entries": []}
    with open(LEDGER_PATH) as f:
        db = json.load(f)
    db.setdefault("entries", [])
    return db


def save_ledger(db):
    db["updated"] = now_iso()
    tmp = LEDGER_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(db, f, indent=2)
    os.replace(tmp, LEDGER_PATH)


def demo_enabled(client):
    return (os.environ.get("BOT_EXECUTE_DEMO_ORDERS") == "1"
            and (
                "external-api.demo.kalshi.co" in client.base_url
                or "demo-api.kalshi.co" in client.base_url
            ))


def record(db, proposal, status, response=None, error=None):
    entry = dict(proposal)
    entry.update({
        "ts": now_iso(),
        "execution_status": status,
        "response": response,
        "error": error,
    })
    db["entries"].append(entry)


def execute_one(client, proposal):
    if proposal.get("source", "kalshi") != "kalshi":
        return "ghost_fallback", None
    if not demo_enabled(client):
        return "ghost_demo_disabled", None
    kwargs = {"yes_price" if proposal["side"] == "yes" else "no_price":
              proposal["limit_price_cents"]}
    return "submitted_demo_order", client.place_order(
        proposal["ticker"],
        proposal["side"],
        proposal["action"],
        proposal["count"],
        **kwargs,
    )


def main():
    ap = argparse.ArgumentParser(description="Execute safe Kalshi demo proposals")
    ap.add_argument("--within-hours", type=int, default=int(os.environ.get("BOT_WITHIN_HOURS", 48)))
    ap.add_argument("--show-skips", action="store_true")
    ap.add_argument("--skip-schedule-match", action="store_true",
                    help="do not require a LoLEsports schedule match")
    args = ap.parse_args()

    client = KalshiClient()
    model = ModelAPI()
    odds = PolyOddsProvider()
    db = load_ledger()

    print(f"model API : {MODEL_API_BASE}")
    print(f"kalshi    : {client.base_url}")
    print(f"demo exec : {'enabled' if demo_enabled(client) else 'disabled'}")
    schedule_matches = None
    if not args.skip_schedule_match:
        slate = client.lol_slate(within_hours=args.within_hours)
        print("schedule  : required; loading LoLEsports matches")
        schedule_matches = build_kalshi_schedule_matches(client, slate)
    else:
        print("schedule  : not required")
    proposals = propose_orders(client, model, within_hours=args.within_hours,
                               include_skips=args.show_skips,
                               odds_provider=odds,
                               schedule_matches=schedule_matches,
                               schedule_required=not args.skip_schedule_match)
    for p in proposals:
        if "skip" in p:
            if args.show_skips:
                record(db, p, "skipped")
                print(f"[skip] {p['event_ticker']}: {p['skip']}")
            continue
        try:
            status, response = execute_one(client, p)
            record(db, p, status, response=response)
            print(f"[{status}] {p.get('source', 'kalshi')} {p['team']} "
                  f"{p['ticker']} edge={p['edge']:+.1%}")
        except KalshiError as e:
            record(db, p, "rejected", error=f"Kalshi {e.status}: {e.body}")
            print(f"[rejected] {p['ticker']}: Kalshi {e.status}: {e.body}")
        except Exception as e:
            record(db, p, "error", error=str(e))
            print(f"[error] {p.get('ticker')}: {e}")
    save_ledger(db)
    print(f"ledger: {LEDGER_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
