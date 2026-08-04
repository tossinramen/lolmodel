"""Minimal, dependency-light Kalshi Trade API v2 client with RSA-PSS request
signing. Reads credentials from the environment (never hard-coded):

    KALSHI_API_KEY_ID          your API key id (a UUID)
    KALSHI_PRIVATE_KEY_PATH    path to a .pem file holding the RSA private key
    KALSHI_PRIVATE_KEY         (alternative) the PEM text inline, \\n-escaped
    KALSHI_API_BASE            base URL incl. /trade-api/v2 (default: demo)

Signing (per Kalshi docs): the message is
    timestamp_ms + METHOD + path         (path includes /trade-api/v2, no query)
signed with RSA-PSS(MGF1-SHA256, salt=digest length), SHA-256, base64-encoded,
sent as KALSHI-ACCESS-SIGNATURE alongside KALSHI-ACCESS-KEY and
KALSHI-ACCESS-TIMESTAMP.

The private key stays in memory only; it is never logged or written anywhere.
"""
from __future__ import annotations

import base64
import datetime
import os
import re
import time
import uuid
from urllib.parse import urlsplit

import requests
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

DEMO_BASE = "https://external-api.demo.kalshi.co/trade-api/v2"
LEGACY_DEMO_BASE = "https://demo-api.kalshi.co/trade-api/v2"
PROD_BASE = "https://api.elections.kalshi.com/trade-api/v2"
LOL_SERIES = "KXLOLGAME"

_MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
     "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], start=1)}
# KXLOLGAME-<YY><MON><DD><HH><MM><teamcode>, e.g. KXLOLGAME-26JUL230500ALJDG
_EVENT_RE = re.compile(r"KXLOLGAME-(\d{2})([A-Z]{3})(\d{2})(\d{2})(\d{2})(.+)")


def parse_lol_event_start(event_ticker):
    """Kick-off time (UTC) encoded in a KXLOLGAME event ticker, or None."""
    m = _EVENT_RE.match(event_ticker or "")
    if not m:
        return None
    yy, mon, dd, hh, mm, _ = m.groups()
    if mon not in _MONTHS:
        return None
    try:
        return datetime.datetime(2000 + int(yy), _MONTHS[mon], int(dd),
                                 int(hh), int(mm),
                                 tzinfo=datetime.timezone.utc)
    except ValueError:
        return None


class KalshiError(RuntimeError):
    """Raised on a non-2xx response; carries status + body for debugging."""

    def __init__(self, status, body):
        self.status = status
        self.body = body
        super().__init__(f"Kalshi API {status}: {body}")


class KalshiClient:
    def __init__(self, key_id=None, private_key_pem=None, base_url=None, timeout=15):
        self.key_id = key_id or os.environ.get("KALSHI_API_KEY_ID")
        if not self.key_id:
            raise ValueError("KALSHI_API_KEY_ID is not set (see .env.example)")
        self.base_url = (base_url or os.environ.get("KALSHI_API_BASE", DEMO_BASE)).rstrip("/")
        self._base_path = urlsplit(self.base_url).path  # e.g. "/trade-api/v2"
        self._pk = self._load_key(private_key_pem)
        self.timeout = timeout
        self.session = requests.Session()

    # ---- auth ---------------------------------------------------------------
    @staticmethod
    def _load_key(inline_pem=None):
        pem = inline_pem or os.environ.get("KALSHI_PRIVATE_KEY")
        if pem:
            pem_bytes = pem.replace("\\n", "\n").encode("utf-8")
        else:
            path = os.environ.get("KALSHI_PRIVATE_KEY_PATH")
            if not path:
                raise ValueError(
                    "Set KALSHI_PRIVATE_KEY_PATH to your .pem file "
                    "(or KALSHI_PRIVATE_KEY inline). See .env.example.")
            with open(path, "rb") as f:
                pem_bytes = f.read()
        return serialization.load_pem_private_key(pem_bytes, password=None)

    def _auth_headers(self, method, sign_path):
        ts = str(int(time.time() * 1000))
        msg = (ts + method.upper() + sign_path).encode("utf-8")
        sig = self._pk.sign(
            msg,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                        salt_length=padding.PSS.DIGEST_LENGTH),
            hashes.SHA256(),
        )
        return {
            "KALSHI-ACCESS-KEY": self.key_id,
            "KALSHI-ACCESS-TIMESTAMP": ts,
            "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode("ascii"),
            "Content-Type": "application/json",
        }

    # ---- transport ----------------------------------------------------------
    @staticmethod
    def _clean_params(params):
        """Kalshi expects lowercase 'true'/'false' and no None values; requests
        would otherwise send Python's 'True'/'False' and drop nothing."""
        if not params:
            return None
        out = {}
        for k, v in params.items():
            if v is None:
                continue
            out[k] = "true" if v is True else "false" if v is False else v
        return out

    def _request(self, method, endpoint, params=None, body=None):
        """endpoint is the path AFTER the base, e.g. '/portfolio/balance'."""
        sign_path = self._base_path + endpoint          # what the server signs
        headers = self._auth_headers(method, sign_path)
        url = self.base_url + endpoint
        r = self.session.request(method, url, headers=headers,
                                 params=self._clean_params(params),
                                 json=body, timeout=self.timeout)
        if not r.ok:
            raise KalshiError(r.status_code, r.text)
        return r.json() if r.content else {}

    # ---- portfolio (authed) -------------------------------------------------
    def get_balance(self):
        return self._request("GET", "/portfolio/balance")

    def get_positions(self, **params):
        return self._request("GET", "/portfolio/positions", params=params)

    def get_fills(self, **params):
        return self._request("GET", "/portfolio/fills", params=params)

    def get_orders(self, **params):
        return self._request("GET", "/portfolio/orders", params=params)

    def place_order(self, ticker, side, action, count, *, type="limit",
                    yes_price=None, no_price=None, client_order_id=None,
                    time_in_force=None, **extra):
        """Place an order.
        side: 'yes' | 'no'   action: 'buy' | 'sell'   count: # contracts
        For limit orders pass yes_price OR no_price in CENTS (1-99).
        """
        body = {
            "ticker": ticker, "side": side, "action": action,
            "count": int(count), "type": type,
            "client_order_id": client_order_id or str(uuid.uuid4()),
        }
        if yes_price is not None:
            body["yes_price"] = int(yes_price)
        if no_price is not None:
            body["no_price"] = int(no_price)
        if time_in_force:
            body["time_in_force"] = time_in_force
        body.update(extra)
        return self._request("POST", "/portfolio/orders", body=body)

    def cancel_order(self, order_id):
        return self._request("DELETE", f"/portfolio/orders/{order_id}")

    # ---- market data (public, but signed requests are fine) -----------------
    def get_exchange_status(self):
        return self._request("GET", "/exchange/status")

    def list_events(self, series_ticker=None, status=None, limit=100, cursor=None):
        params = {"limit": limit}
        if series_ticker:
            params["series_ticker"] = series_ticker
        if status:
            params["status"] = status
        if cursor:
            params["cursor"] = cursor
        return self._request("GET", "/events", params=params)

    def get_event(self, event_ticker, with_nested_markets=True):
        return self._request("GET", f"/events/{event_ticker}",
                             params={"with_nested_markets": with_nested_markets})

    def list_markets(self, **params):
        return self._request("GET", "/markets", params=params)

    def get_market(self, ticker):
        return self._request("GET", f"/markets/{ticker}")

    def event_markets(self, event_ticker):
        """The markets under an event, wherever Kalshi nests them."""
        d = self.get_event(event_ticker, with_nested_markets=True)
        return d.get("markets") or d.get("event", {}).get("markets") or []

    # ---- LoL convenience ----------------------------------------------------
    def list_lol_events(self, status=None, limit=100, cursor=None):
        """League of Legends game events (all statuses by default)."""
        return self.list_events(series_ticker=LOL_SERIES, status=status,
                                limit=limit, cursor=cursor)

    def lol_slate(self, within_hours=48, since_start_of_today=True, max_pages=3):
        """LoL games as (start_utc, event_ticker), sorted by kick-off.

        Includes everything from 00:00 UTC today (so already-played games in
        today's slate still show) out to now + `within_hours`. Events come
        newest-first, so a couple of pages covers the near-term window.
        """
        now = datetime.datetime.now(datetime.timezone.utc)
        horizon = now + datetime.timedelta(hours=within_hours)
        lo = (now.replace(hour=0, minute=0, second=0, microsecond=0)
              if since_start_of_today else now)
        found, cursor = [], None
        for _ in range(max_pages):
            page = self.list_lol_events(limit=100, cursor=cursor)
            evs = page.get("events", [])
            for e in evs:
                et = e.get("event_ticker")
                st = parse_lol_event_start(et)
                if st is not None and lo <= st <= horizon:
                    found.append((st, et))
            cursor = page.get("cursor")
            if not cursor or not evs:
                break
        found.sort()
        return found
