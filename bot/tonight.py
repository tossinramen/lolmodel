"""Tonight's LoL matches from the lolesports schedule, matched to their Kalshi
markets (match winner + per-map winner) with live volume and prices.


    python bot/tonight.py                 # next 24h, tier-1 leagues
    python bot/tonight.py 36              # next 36h
    python bot/tonight.py 24 all          # include every league
"""
import json
import re
import sys
import urllib.request
import datetime as dt

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
LOLESPORTS = "https://esports-api.lolesports.com/persisted/gw"
LOL_KEY = "0TvQnueqKa5mxJntVWt0w4LpLfEkrV1Ta8rQBb9Z"
WEB = "https://kalshi.com/markets/kxlolgame/league-of-legends-game"

MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
     "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}
EVENT_RE = re.compile(r"KXLOLGAME-(\d{2})([A-Z]{3})(\d{2})(\d{2})(\d{2})(.+)")
TIER1 = ("lck", "lpl", "lec", "lcs", "lcp", "msi", "worlds", "ewc",
         "challengers korea", "lck challengers")

try:
    from zoneinfo import ZoneInfo
    ET = ZoneInfo("America/New_York")
except Exception:
    ET = None


def get(url, headers=None):
    req = urllib.request.Request(url, headers=headers or {})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)



ALIASES = [
    {"krx", "drx", "krxchallengers", "drxchallengers"},
    {"bfx", "foxy", "bnkfearxyouth", "bnkfearx"},
    {"bro", "oksavingsbankbrion", "hanjinbrion"},
    {"ns", "nsea", "nongshimredforce", "nongshimesportsacademy"},
    {"dk", "dkc", "dpluskiachallengers", "dkchallengers"},
]


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def aliased(a, b):
    x, y = norm(a), norm(b)
    return any(x in grp and y in grp for grp in ALIASES)


def alike(a, b):
    x, y = norm(a), norm(b)
    return bool(x and y) and (x == y or (len(x) >= 3 and len(y) >= 3
                                         and (x in y or y in x)))


def event_start(ticker):
    """Kick-off from a KXLOLGAME ticker, returned in UTC.

    The timestamp baked into the ticker is US Eastern, not UTC:
    KXLOLGAME-26AUG050500LGDJDG is 05:00 ET = 09:00 UTC.
    """
    m = EVENT_RE.match(ticker or "")
    if not m:
        return None
    yy, mon, dd, hh, mi, _ = m.groups()
    if mon not in MONTHS:
        return None
    naive = dt.datetime(2000 + int(yy), MONTHS[mon], int(dd), int(hh), int(mi))
    if ET is None:
        return naive.replace(tzinfo=dt.timezone.utc)
    return naive.replace(tzinfo=ET).astimezone(dt.timezone.utc)


def event_codes(ticker):
    """Trailing team-code blob of a KXLOLGAME ticker, e.g. 'LGDJDG'."""
    m = EVENT_RE.match(ticker or "")
    return m.group(6).upper() if m else ""


def lolesports_schedule(hours, tier1_only):
    """Upcoming matches: [(start_utc, league, teamA, teamB, bestOf)]"""
    d = get(f"{LOLESPORTS}/getSchedule?hl=en-US", {"x-api-key": LOL_KEY})
    evs = d.get("data", {}).get("schedule", {}).get("events", []) or []
    now = dt.datetime.now(dt.timezone.utc)
    out = []
    for e in evs:
        if e.get("type") and e["type"] != "match":
            continue
        m = e.get("match") or {}
        teams = m.get("teams") or []
        if len(teams) != 2:
            continue
        try:
            st = dt.datetime.fromisoformat(e["startTime"].replace("Z", "+00:00"))
        except Exception:
            continue
        if not (now - dt.timedelta(hours=3) <= st <= now + dt.timedelta(hours=hours)):
            continue
        league = (e.get("league") or {}).get("name", "")
        if tier1_only and not any(k in league.lower() for k in TIER1):
            continue
        bo = (m.get("strategy") or {}).get("count")
        out.append((st, league, teams[0].get("name", "?"),
                    teams[1].get("name", "?"), bo, e.get("state"),
                    (teams[0].get("code") or "").upper(),
                    (teams[1].get("code") or "").upper()))
    out.sort()
    return out


def kalshi_events(hours):
    """Open KXLOLGAME events in window: {event_ticker: start_utc}"""
    out, cursor = {}, None
    now = dt.datetime.now(dt.timezone.utc)
    for _ in range(4):
        url = f"{KALSHI}/events?series_ticker=KXLOLGAME&limit=200&status=open"
        if cursor:
            url += f"&cursor={cursor}"
        d = get(url)
        for e in d.get("events", []):
            t = e.get("event_ticker")
            st = event_start(t)
            if st and now - dt.timedelta(hours=4) <= st <= now + dt.timedelta(hours=hours):
                out[t] = st
        cursor = d.get("cursor")
        if not cursor or not d.get("events"):
            break
    return out


def markets_for(event_ticker):
    try:
        return get(f"{KALSHI}/markets?event_ticker={event_ticker}").get("markets", [])
    except Exception:
        return []


def map_markets_for(event_ticker, max_maps=5):
    """KXLOLMAP-<code>-<n>-<TEAM>; only fetchable by exact ticker."""
    code = event_ticker.replace("KXLOLGAME-", "")
    out = []

    teams = [m["ticker"].rsplit("-", 1)[-1] for m in markets_for(event_ticker)]
    for n in range(1, max_maps + 1):
        found = False
        for tm in teams:
            t = f"KXLOLMAP-{code}-{n}-{tm}"
            try:
                m = get(f"{KALSHI}/markets/{t}").get("market")
            except Exception:
                m = None
            if m:
                out.append(m)
                found = True
        if not found:
            break
    return out


def fmt_money(v):
    try:
        return f"${float(v):,.2f}"
    except (TypeError, ValueError):
        return "—"


def fmt_vol(v):
    try:
        return f"{float(v):,.0f}"
    except (TypeError, ValueError):
        return "0"


def main():
    hours = int(sys.argv[1]) if len(sys.argv) > 1 else 24
    tier1 = not (len(sys.argv) > 2 and sys.argv[2].lower() == "all")

    sched = lolesports_schedule(hours, tier1)
    kevents = kalshi_events(hours)
    now = dt.datetime.now(dt.timezone.utc)
    print(f"now {now.strftime('%Y-%m-%d %H:%M')}UTC | next {hours}h | "
          f"{len(sched)} scheduled matches | {len(kevents)} Kalshi events\n")

    mk_cache = {}

    def markets_cached(et):
        if et not in mk_cache:
            mk_cache[et] = markets_for(et)
        return mk_cache[et]

    matched = 0
    for st, league, a, b, bo, state, ca, cb in sched:

        best, best_score = None, 0
        for et, kst in kevents.items():
            if abs((kst - st).total_seconds()) > 2 * 3600:
                continue
            blob = event_codes(et)
            score = 0
            if ca and ca in blob:
                score += 2
            if cb and cb in blob:
                score += 2
            mk = markets_cached(et)
            names = [m.get("yes_sub_title", "") for m in mk]
            tickcodes = [m["ticker"].rsplit("-", 1)[-1].upper() for m in mk]
            if (any(alike(a, n) or aliased(a, n) for n in names)
                    or ca in tickcodes or any(aliased(ca, t) for t in tickcodes)):
                score += 2
            if (any(alike(b, n) or aliased(b, n) for n in names)
                    or cb in tickcodes or any(aliased(cb, t) for t in tickcodes)):
                score += 2
            if score > best_score:
                best, best_score = (et, mk), score
        # need both sides identified, not just one
        hit = best if best_score >= 3 else None

        when = st.strftime("%m-%d %H:%M") + "UTC"
        if ET:
            when += "  " + st.astimezone(ET).strftime("%I:%M%p ET").lstrip("0")
        head = f"{when}  [{league}]  {a} vs {b}" + (f"  (BO{bo})" if bo else "")
        if state and state != "unstarted":
            head += f"  <{state}>"
        print(head)

        if not hit:
            print("    no Kalshi market found\n")
            continue
        matched += 1
        et, mk = hit
        print(f"    event: {et}")
        print(f"    {WEB}/{et.lower()}")
        print("    MATCH WINNER:")
        for m in mk:
            print(f"      {m['ticker']:<38} {m.get('yes_sub_title',''):<26}"
                  f" bid {fmt_money(m.get('yes_bid_dollars'))} /"
                  f" ask {fmt_money(m.get('yes_ask_dollars'))}"
                  f"   vol {fmt_vol(m.get('volume_fp'))}"
                  f"  OI {fmt_vol(m.get('open_interest_fp'))}")
        maps = map_markets_for(et)
        if maps:
            print("    PER-MAP WINNER:")
            for m in maps:
                print(f"      {m['ticker']:<38} {m.get('yes_sub_title',''):<26}"
                      f" bid {fmt_money(m.get('yes_bid_dollars'))} /"
                      f" ask {fmt_money(m.get('yes_ask_dollars'))}"
                      f"   vol {fmt_vol(m.get('volume_fp'))}")
        print()

    print(f"matched {matched}/{len(sched)} scheduled matches to Kalshi markets")


if __name__ == "__main__":
    main()
