"""Polymarket odds fallback for empty Kalshi LoL books."""
from __future__ import annotations

import json
import time
import urllib.request

from lolesports_schedule import team_key
from matcher import kelly_from_price

GAMMA = "https://gamma-api.polymarket.com"


def _team_match(a, b):
    ak, bk = team_key(a), team_key(b)
    return bool(ak and bk and (ak == bk or ak in bk or bk in ak))


def parse_gamma_events(events):
    out = []
    for ev in events or []:
        title = ev.get("title", "")
        is_match = title.lower().startswith(("lol:", "league of legends:"))
        for m in ev.get("markets", []):
            if m.get("closed"):
                continue
            try:
                outcomes = json.loads(m["outcomes"])
                prices = [float(p) for p in json.loads(m["outcomePrices"])]
            except (KeyError, TypeError, ValueError):
                continue
            question = m.get("question") or title
            h2h = (len(outcomes) == 2 and not any(
                str(o).lower() in ("yes", "no") for o in outcomes))
            if not h2h and not is_match:
                continue
            out.append({
                "marketId": str(m.get("id") or m.get("conditionId") or ""),
                "eventTitle": title,
                "question": question,
                "outcomes": outcomes,
                "prices": prices,
                "gameStartTime": m.get("gameStartTime"),
                "endDate": m.get("endDate"),
                "volume": m.get("volume"),
            })
    return out


class PolyOddsProvider:
    def __init__(self, markets=None, timeout=15):
        self._markets = markets
        self.timeout = timeout

    def markets(self):
        if self._markets is not None:
            return self._markets
        req = urllib.request.Request(
            f"{GAMMA}/events?tag_slug=league-of-legends&closed=false&limit=100"
            "&order=startDate&ascending=false",
            headers={"User-Agent": "tahmodel-bot"},
        )
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            events = json.load(r)
        self._markets = parse_gamma_events(events)
        return self._markets

    def best_quote(self, team_a, team_b, p_a, start_utc=None):
        best = None
        for market in self.markets():
            outcomes = market.get("outcomes") or []
            prices = market.get("prices") or []
            if len(outcomes) != 2 or len(prices) != 2:
                continue
            idx_a = idx_b = None
            for i, outcome in enumerate(outcomes):
                if _team_match(team_a, outcome):
                    idx_a = i
                if _team_match(team_b, outcome):
                    idx_b = i
            if idx_a is None or idx_b is None or idx_a == idx_b:
                continue
            for idx, team, p_win in ((idx_a, team_a, p_a), (idx_b, team_b, 1.0 - p_a)):
                price = float(prices[idx])
                if price <= 0 or price >= 1:
                    continue
                edge, units = kelly_from_price(p_win, price)
                cand = {
                    "source": "polymarket",
                    "market_id": market.get("marketId"),
                    "ticker": f"POLY-{market.get('marketId')}",
                    "team": team,
                    "side": "yes",
                    "outcome": outcomes[idx],
                    "limit_price_cents": int(round(price * 100)),
                    "price": round(price, 4),
                    "p_win": round(p_win, 4),
                    "edge": round(edge, 4),
                    "units": round(units, 3),
                    "question": market.get("question"),
                    "event_title": market.get("eventTitle"),
                    "fetched_at": int(time.time()),
                }
                if best is None or cand["edge"] > best["edge"]:
                    best = cand
        return best
