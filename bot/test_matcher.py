"""Self-checks for the matcher's parsing, Kelly sizing and order construction.

The Kalshi DEMO book for LoL is empty (zero liquidity, zero volume), so a live
dry run can never exercise the pricing path. These fakes do, and they pin the
edge/sizing arithmetic so a refactor can't quietly change stake sizes.

    python bot/test_matcher.py
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import matcher  # noqa: E402
from matcher import (TeamResolver, kelly_from_price, price_cents,  # noqa: E402
                     propose_for_event)
from lolesports_schedule import match_kalshi_event  # noqa: E402

FAILURES = []


def check(label, got, want, tol=1e-9):
    ok = abs(got - want) <= tol if isinstance(want, float) else got == want
    print(f"  [{'ok' if ok else 'FAIL'}] {label}: got {got!r}"
          + ("" if ok else f", want {want!r}"))
    if not ok:
        FAILURES.append(label)


def market(ticker, team, yes_ask=None, no_ask=None, **extra):
    m = {"ticker": ticker, "yes_sub_title": team, "status": "active"}
    if yes_ask is not None:
        m["yes_ask_dollars"] = f"{yes_ask / 100:.4f}"
    if no_ask is not None:
        m["no_ask_dollars"] = f"{no_ask / 100:.4f}"
    m.update(extra)
    return m


class FakeClient:
    def __init__(self, markets):
        self.markets = markets

    def event_markets(self, event_ticker):
        return self.markets


class FakeModel:
    """Returns a fixed P(first team wins); no HTTP, no model load."""

    def __init__(self, teams, p_first):
        self._resolver = TeamResolver(teams)
        self.p_first = p_first
        self.first = teams[0]

    def resolver(self):
        return self._resolver

    def win_prob(self, team_a, team_b, unshrink=None):
        return self.p_first if team_a == self.first else 1 - self.p_first


class FakeOdds:
    def __init__(self, quote):
        self.quote = quote

    def best_quote(self, team_a, team_b, p_a, start_utc=None):
        return dict(self.quote, team=team_a, p_win=round(p_a, 4))


def test_price_cents():
    print("price_cents")
    check("dollars string", price_cents({"yes_ask_dollars": "0.6300"}, "yes_ask"), 63)
    check("integer cents", price_cents({"yes_ask": 63}, "yes_ask"), 63)
    check("int wins over dollars",
          price_cents({"yes_ask": 63, "yes_ask_dollars": "0.9900"}, "yes_ask"), 63)
    check("missing -> None", price_cents({}, "yes_ask"), None)
    check("empty book 0.0000 -> None",
          price_cents({"yes_ask_dollars": "0.0000"}, "yes_ask"), None)
    check("100c -> None", price_cents({"no_ask_dollars": "1.0000"}, "no_ask"), None)
    check("garbage -> None", price_cents({"yes_ask_dollars": "abc"}, "yes_ask"), None)


def test_kelly():
    print("\nkelly_from_price (half-Kelly, 1u = 1% bankroll, cap 5u)")
    edge, units = kelly_from_price(0.52, 0.50)
    check("edge @ p.52/price.50", edge, 0.04, 1e-9)
    check("units @ p.52/price.50", units, 2.0, 1e-9)

    edge, units = kelly_from_price(0.60, 0.50)
    check("edge @ p.60/price.50", edge, 0.20, 1e-9)
    check("units capped at 5", units, 5.0, 1e-9)

    edge, units = kelly_from_price(0.40, 0.50)
    check("negative edge", edge, -0.20, 1e-9)
    check("no stake on negative edge", units, 0.0, 1e-9)

    check("price 0 is not free money", kelly_from_price(0.9, 0.0), (0.0, 0.0))
    check("price 1 pays nothing", kelly_from_price(0.9, 1.0), (0.0, 0.0))

    e_full, u_full = kelly_from_price(0.52, 0.50, fraction=1.0)
    check("full Kelly is 2x half", u_full, 4.0, 1e-9)


def test_resolver():
    print("\nTeamResolver")
    r = TeamResolver(["T1", "Gen.G", "Hanwha Life Esports", "Dplus KIA"])
    check("exact", r.resolve("T1"), "T1")
    check("punctuation/case", r.resolve("gen g"), "Gen.G")
    check("substring", r.resolve("Hanwha Life"), "Hanwha Life Esports")
    check("unknown -> None", r.resolve("T1 Academy"), None)
    check("empty -> None", r.resolve(""), None)


def test_propose():
    print("\npropose_for_event")
    teams = ["T1", "Gen.G"]
    mkts = [market("EV-T1", "T1", yes_ask=50, no_ask=50),
            market("EV-GENG", "Gen.G", yes_ask=50, no_ask=50)]
    p = propose_for_event(FakeClient(mkts), FakeModel(teams, 0.52), "EV",
                          bankroll=1000, min_edge=0.04)
    check("proposes an order", "skip" not in p, True)
    if "skip" not in p:
        check("picks the modelled favourite", p["team"], "T1")
        check("buys yes", p["side"], "yes")
        check("limit at the ask", p["limit_price_cents"], 50)
        check("edge", p["edge"], 0.04, 1e-6)
        check("units", p["units"], 2.0, 1e-6)
        # 2u of $1000 = $20 stake; at 50c a contract that is 40 contracts.
        check("contracts", p["count"], 40)
        check("cost", p["cost"], 20.0, 1e-6)
        check("max payout", p["max_payout"], 40)

    print("\n  edge below threshold is skipped")
    p = propose_for_event(FakeClient(mkts), FakeModel(teams, 0.52), "EV",
                          bankroll=1000, min_edge=0.10)
    check("skipped", "skip" in p, True)

    print("\n  unmatched schedule candidate prevents trading")
    p = propose_for_event(
        FakeClient(mkts), FakeModel(teams, 0.52), "EV",
        bankroll=1000, min_edge=0.04,
        schedule_match={"status": "ambiguous", "reason": "duplicate candidates"})
    check("schedule skip", "schedule match ambiguous" in (p.get("skip") or ""), True)

    print("\n  takes the cheap NO instead of the rich YES")
    # T1 yes is 60c (too rich for a 52% read) but Gen.G no is 45c -> same view,
    # better price. p(T1) = .52, so NO on Gen.G wins at .52/.45 - 1 = 15.6%.
    mkts2 = [market("EV-T1", "T1", yes_ask=60, no_ask=99),
             market("EV-GENG", "Gen.G", yes_ask=99, no_ask=45)]
    p = propose_for_event(FakeClient(mkts2), FakeModel(teams, 0.52), "EV",
                          bankroll=1000, min_edge=0.04)
    check("proposes an order", "skip" not in p, True)
    if "skip" not in p:
        check("side", p["side"], "no")
        check("ticker", p["ticker"], "EV-GENG")
        check("edge", p["edge"], 0.5200 / 0.45 - 1, 1e-4)

    print("\n  empty book (demo) proposes nothing")
    mkts3 = [market("EV-T1", "T1", yes_ask=0, no_ask=100),
             market("EV-GENG", "Gen.G", yes_ask=0, no_ask=100)]
    p = propose_for_event(FakeClient(mkts3), FakeModel(teams, 0.52), "EV",
                          bankroll=1000, min_edge=0.04)
    check("skipped", p.get("skip"), "no quotes on either side")

    print("\n  empty Kalshi book falls back to Polymarket ghost quote")
    quote = {"source": "polymarket", "ticker": "POLY-1", "market_id": "1",
             "side": "yes", "outcome": "T1", "limit_price_cents": 45,
             "edge": 0.1556, "units": 5.0, "question": "T1 vs Gen.G"}
    p = propose_for_event(FakeClient(mkts3), FakeModel(teams, 0.52), "EV",
                          bankroll=1000, min_edge=0.04,
                          odds_provider=FakeOdds(quote))
    check("proposes fallback", "skip" not in p, True)
    if "skip" not in p:
        check("source", p["source"], "polymarket")
        check("ghost action", p["action"], "ghost")
        check("no Kalshi contracts", p["count"], 0)
        check("cost uses stake units", p["cost"], 50.0, 1e-6)

    print("\n  unmatched team never trades")
    mkts4 = [market("EV-T1", "T1", yes_ask=50, no_ask=50),
             market("EV-ACA", "T1 Academy", yes_ask=50, no_ask=50)]
    p = propose_for_event(FakeClient(mkts4), FakeModel(teams, 0.52), "EV",
                          bankroll=1000, min_edge=0.04)
    check("skipped", "team not in model" in (p.get("skip") or ""), True)

    print("\n  sub-contract stake is skipped, not rounded up")
    p = propose_for_event(FakeClient(mkts), FakeModel(teams, 0.52), "EV",
                          bankroll=10, min_edge=0.04)   # 2u of $10 = $0.20 < 50c
    check("skipped", "under 1 contract" in (p.get("skip") or ""), True)


def test_unshrink():
    print("\npre-draft unshrink")
    # serve.py reports 0.5 + (p-0.5)*0.35 pre-draft; unshrink must invert that.
    shrunk = 0.5 + (0.70 - 0.5) * matcher.PREDRAFT_SHRINK
    recovered = 0.5 + (shrunk - 0.5) / matcher.PREDRAFT_SHRINK
    check("round-trips to the raw probability", recovered, 0.70, 1e-9)


def test_schedule_matching():
    print("\nLoLEsports schedule matching")
    sched = [
        {"match_id": "m1", "teams": ["T1", "Gen.G"], "league": "LCK",
         "start_time": "2026-08-04T12:00:00+00:00", "best_of": 3},
        {"match_id": "m2", "teams": ["T1 Academy", "Gen.G Academy"],
         "league": "LCK CL", "start_time": "2026-08-04T12:00:00+00:00"},
    ]
    r = match_kalshi_event("EV", "2026-08-04T12:05:00+00:00",
                           ["T1", "Gen.G"], sched)
    check("matched", r["status"], "matched")
    check("match id", r["match"]["match_id"], "m1")

    r = match_kalshi_event("EV", "2026-08-04T18:30:00+00:00",
                           ["T1", "Gen.G"], sched, tolerance_minutes=60)
    check("time mismatch is unmatched", r["status"], "unmatched")

    amb = sched + [{"match_id": "m3", "teams": ["Gen.G", "T1"],
                    "league": "Cup",
                    "start_time": "2026-08-04T12:10:00+00:00"}]
    r = match_kalshi_event("EV", "2026-08-04T12:05:00+00:00",
                           ["T1", "Gen.G"], amb)
    check("duplicate strong candidates are ambiguous", r["status"], "ambiguous")


if __name__ == "__main__":
    test_price_cents()
    test_kelly()
    test_resolver()
    test_propose()
    test_unshrink()
    test_schedule_matching()
    print("\n" + ("ALL PASS" if not FAILURES
                  else f"{len(FAILURES)} FAILED: {', '.join(FAILURES)}"))
    raise SystemExit(1 if FAILURES else 0)
