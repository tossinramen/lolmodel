"""Match Kalshi LoL markets to model predictions and size the orders.

Nothing here places an order. `propose_orders()` returns proposals only; the
caller decides what to do with them (see dry_run.py).

The bot deliberately does NOT import model/serve.py — loading numpy + sklearn +
lightgbm costs ~250MB resident, which the 512MB droplet cannot spare. It talks
to the already-deployed model API over HTTP instead (~50MB total footprint).

Config (env, all optional except the Kalshi creds read by kalshi_client):
    MODEL_API_BASE     model API root (default http://localhost:8000)
    BOT_BANKROLL       bankroll in dollars for sizing        (default 1000)
    BOT_MIN_EDGE       skip proposals under this EV per $1   (default 0.04)
    BOT_KELLY_FRACTION fraction of full Kelly                (default 0.5)
    BOT_MAX_UNITS      cap on units, 1u = 1% of bankroll     (default 5)
    BOT_UNSHRINK       '1' to undo the model's pre-draft shrink (see below)

A note on the probability used. /predict multiplies its output toward 0.5 by
`shrink = 0.35 + 0.65 * draft_completeness`. With no champions locked in that
is 0.35, so a true 70% read is reported as 57%. That shrink exists to express
draft uncertainty on the site; for a pre-match moneyline it also squashes the
team-strength signal we DO know. BOT_UNSHRINK=1 reverses it. Default is off
(conservative: fewer, larger-edge bets).
"""
from __future__ import annotations

import math
import os
import re

import requests

MODEL_API_BASE = os.environ.get("MODEL_API_BASE", "http://localhost:8000").rstrip("/")
BANKROLL = float(os.environ.get("BOT_BANKROLL", 1000))
MIN_EDGE = float(os.environ.get("BOT_MIN_EDGE", 0.04))
KELLY_FRACTION = float(os.environ.get("BOT_KELLY_FRACTION", 0.5))
MAX_UNITS = float(os.environ.get("BOT_MAX_UNITS", 5))
UNSHRINK = os.environ.get("BOT_UNSHRINK", "").strip() in ("1", "true", "yes")

PREDRAFT_SHRINK = 0.35  # serve.py: 0.35 + 0.65 * completeness, completeness = 0


# ---- team-name matching (ported from serve.py resolve_team) -----------------
def _tkey(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


class TeamResolver:
    """Maps Kalshi's team labels onto the model's team keys.

    Same exact -> normalized -> unique-substring ladder as serve.py's
    resolve_team, but seeded from /teams so the bot needs no artifacts on disk.
    Returns None (not the input) when nothing matches, because an unmatched
    team means we must NOT trade that game.
    """

    def __init__(self, teams):
        self.teams = list(teams)
        self.by_key = {_tkey(t): t for t in self.teams}

    def resolve(self, name):
        if not name:
            return None
        if name in self.by_key.values():
            return name
        k = _tkey(name)
        if k in self.by_key:
            return self.by_key[k]
        if k:
            cands = [t for kk, t in self.by_key.items()
                     if len(kk) >= 3 and (k in kk or kk in k)]
            if len(cands) == 1:
                return cands[0]
            if cands:
                return min(cands, key=lambda t: abs(len(_tkey(t)) - len(k)))
        return None


# ---- model API --------------------------------------------------------------
class ModelAPI:
    """Thin HTTP client for the deployed serve.py."""

    def __init__(self, base=None, timeout=15):
        self.base = (base or MODEL_API_BASE).rstrip("/")
        self.timeout = timeout
        self.session = requests.Session()
        self._resolver = None

    def teams(self):
        r = self.session.get(f"{self.base}/teams", timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def resolver(self):
        if self._resolver is None:
            self._resolver = TeamResolver(self.teams())
        return self._resolver

    def _predict(self, blue_team, red_team):
        r = self.session.post(
            f"{self.base}/predict",
            json={"blue": [], "red": [], "blueTeam": blue_team, "redTeam": red_team},
            timeout=self.timeout)
        r.raise_for_status()
        return r.json()

    def win_prob(self, team_a, team_b, unshrink=None):
        """P(team_a beats team_b) with no draft known.

        Side matters to the model (elo_diff is blue-minus-red), but a pre-match
        market does not tell us who is on blue. Averaging both orderings cancels
        the side term out instead of silently handing team_a the blue-side edge.
        """
        p_ab = self._predict(team_a, team_b).get("withTeam")
        p_ba = self._predict(team_b, team_a).get("withTeam")
        if p_ab is None or p_ba is None:
            return None
        p = (float(p_ab) + (1.0 - float(p_ba))) / 2.0
        if UNSHRINK if unshrink is None else unshrink:
            p = min(max(0.5 + (p - 0.5) / PREDRAFT_SHRINK, 0.01), 0.99)
        return p


# ---- sizing -----------------------------------------------------------------
def kelly_from_price(p, price, fraction=KELLY_FRACTION, cap=MAX_UNITS):
    """Kelly stake for buying a binary outcome at `price` believing `p`.

    Ported from the site's kellyFromPrice. `price` is per $1 of payout (0-1).
    Returns (edge, units) where edge is EV per $1 staked and 1u = 1% bankroll.
    """
    if not price or price <= 0 or price >= 1:
        return 0.0, 0.0
    edge = p / price - 1
    f = (p - price) / (1 - price)
    units = min(max(f, 0.0) * 100 * fraction, cap)
    return edge, units


def price_cents(market, field):
    """Read a quote in cents. field is 'yes_ask', 'no_bid', ...

    Kalshi returns prices as `<field>_dollars` strings ("0.6300") on the current
    API; older/other responses use an integer-cents `<field>`. Handle both, and
    treat 0 and 100 as "no quote" — an empty book reports 0.0000 on the ask
    side, which would otherwise read as a free contract with infinite edge.
    """
    v = market.get(field)
    if v is None:
        d = market.get(f"{field}_dollars")
        if d is None:
            return None
        try:
            v = round(float(d) * 100)
        except (TypeError, ValueError):
            return None
    v = int(v)
    return v if 0 < v < 100 else None


def _candidates(market, p_yes):
    """The two ways to take a view on one Kalshi market, priced at the ASK.

    Quoting off the ask (what a taker actually pays), not the mid, keeps the
    edge honest — mid-based edges vanish the moment you cross the spread.
    """
    out = []
    yes_ask = price_cents(market, "yes_ask")
    no_ask = price_cents(market, "no_ask")
    if yes_ask is not None:
        out.append(("yes", yes_ask, p_yes))
    if no_ask is not None:
        out.append(("no", no_ask, 1.0 - p_yes))
    return out


def propose_for_event(client, model, event_ticker, start_utc=None,
                      bankroll=None, min_edge=None, odds_provider=None,
                      schedule_match=None):
    """Best proposed order for one Kalshi LoL event, or a dict explaining why not.

    Returns a dict with 'skip' set when no order is warranted.
    """
    bankroll = BANKROLL if bankroll is None else bankroll
    min_edge = MIN_EDGE if min_edge is None else min_edge
    base = {"event_ticker": event_ticker,
            "start_utc": start_utc.isoformat() if start_utc else None}
    if schedule_match:
        base["schedule_match"] = schedule_match
        if schedule_match.get("status") != "matched":
            return {**base, "skip": (
                f"schedule match {schedule_match.get('status')}: "
                f"{schedule_match.get('reason')}"
            )}

    markets = [m for m in client.event_markets(event_ticker)
               if m.get("status") in (None, "active", "initialized", "open")]
    if len(markets) != 2:
        return {**base, "skip": f"expected 2 team markets, found {len(markets)}"}

    resolver = model.resolver()
    labels = [m.get("yes_sub_title") or m.get("subtitle") or "" for m in markets]
    resolved = [resolver.resolve(lbl) for lbl in labels]
    base["kalshi_teams"] = labels
    base["model_teams"] = resolved
    if not all(resolved):
        unknown = [l for l, r in zip(labels, resolved) if not r]
        return {**base, "skip": f"team not in model: {', '.join(unknown)}"}
    if resolved[0] == resolved[1]:
        return {**base, "skip": f"both markets resolved to {resolved[0]}"}

    p0 = model.win_prob(resolved[0], resolved[1])
    if p0 is None:
        return {**base, "skip": "model returned no probability"}
    base["model_prob"] = {resolved[0]: round(p0, 4), resolved[1]: round(1 - p0, 4)}

    best = None
    for market, team, p_yes in ((markets[0], resolved[0], p0),
                                (markets[1], resolved[1], 1 - p0)):
        for side, price_cents, p_win in _candidates(market, p_yes):
            edge, units = kelly_from_price(p_win, price_cents / 100.0)
            cand = {"source": "kalshi",
                    "ticker": market.get("ticker"), "team": team, "side": side,
                    "limit_price_cents": price_cents, "p_win": round(p_win, 4),
                    "edge": round(edge, 4), "units": round(units, 3)}
            if best is None or cand["edge"] > best["edge"]:
                best = cand

    if best is None:
        if odds_provider is not None:
            best = odds_provider.best_quote(resolved[0], resolved[1], p0,
                                            start_utc=start_utc)
            if best is not None:
                base["best"] = best
                if best["edge"] < min_edge:
                    return {**base, "skip": (
                        f"fallback edge {best['edge']:.1%} below {min_edge:.1%}"
                    )}
                stake = bankroll * best["units"] / 100.0
                if stake <= 0:
                    return {**base, "skip": "fallback stake is zero"}
                return {**base,
                        "action": "ghost",
                        "source": best.get("source", "fallback"),
                        "ticker": best["ticker"],
                        "market_id": best.get("market_id"),
                        "team": best["team"],
                        "side": best["side"],
                        "outcome": best.get("outcome"),
                        "count": 0,
                        "limit_price_cents": best["limit_price_cents"],
                        "cost": round(stake, 2),
                        "max_payout": round(stake / (best["limit_price_cents"] / 100.0), 2),
                        "p_win": best["p_win"],
                        "edge": best["edge"],
                        "units": best["units"],
                        "fallback": True,
                        "fallback_question": best.get("question"),
                        "fallback_event_title": best.get("event_title")}
        return {**base, "skip": "no quotes on either side"}
    base["best"] = best
    if best["edge"] < min_edge:
        return {**base, "skip": f"edge {best['edge']:.1%} below {min_edge:.1%}"}

    stake = bankroll * best["units"] / 100.0
    cost_per_contract = best["limit_price_cents"] / 100.0
    contracts = int(math.floor(stake / cost_per_contract)) if cost_per_contract else 0
    if contracts < 1:
        return {**base, "skip": f"stake ${stake:.2f} buys under 1 contract"}

    return {**base,
            "action": "buy",
            "ticker": best["ticker"],
            "team": best["team"],
            "side": best["side"],
            "count": contracts,
            "limit_price_cents": best["limit_price_cents"],
            "cost": round(contracts * cost_per_contract, 2),
            "max_payout": contracts,
            "p_win": best["p_win"],
            "edge": best["edge"],
            "units": best["units"]}


def propose_orders(client, model=None, within_hours=48, bankroll=None,
                   min_edge=None, include_skips=False, odds_provider=None,
                   schedule_matches=None, schedule_required=False):
    """Proposed orders across the near-term Kalshi LoL slate. Places nothing."""
    model = model or ModelAPI()
    out = []
    for start, event_ticker in client.lol_slate(within_hours=within_hours):
        try:
            sched = (schedule_matches or {}).get(event_ticker)
            if schedule_required and not sched:
                p = {"event_ticker": event_ticker,
                     "start_utc": start.isoformat() if start else None,
                     "skip": "schedule match required but unavailable"}
                if include_skips:
                    out.append(p)
                continue
            p = propose_for_event(client, model, event_ticker, start,
                                  bankroll=bankroll, min_edge=min_edge,
                                  odds_provider=odds_provider,
                                  schedule_match=sched)
        except Exception as e:
            p = {"event_ticker": event_ticker, "skip": f"error: {e}"}
        if "skip" not in p or include_skips:
            out.append(p)
    return out
