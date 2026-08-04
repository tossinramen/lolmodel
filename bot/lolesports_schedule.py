"""LoLEsports schedule matching helpers for Kalshi LoL events.

The trading bot needs a conservative identity layer: team labels alone are not
enough, and event tickers alone do not prove which LoLEsports match should be
settled later. This module keeps the matching logic small, deterministic, and
testable without network access.
"""
from __future__ import annotations

import datetime as dt
import json
import re
import urllib.request

LOLESPORTS = "https://esports-api.lolesports.com/persisted/gw"
LOL_KEY = "0TvQnueqKa5mxJntVWt0w4LpLfEkrV1Ta8rQBb9Z"
HEADERS = {"x-api-key": LOL_KEY}


def team_key(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def parse_time(value):
    if value is None or isinstance(value, dt.datetime):
        return value
    s = str(value).replace("Z", "+00:00")
    try:
        out = dt.datetime.fromisoformat(s)
    except ValueError:
        return None
    if out.tzinfo is None:
        out = out.replace(tzinfo=dt.timezone.utc)
    return out.astimezone(dt.timezone.utc)


def _team_match(a, b):
    ak, bk = team_key(a), team_key(b)
    if not ak or not bk:
        return False
    return ak == bk or (len(ak) >= 3 and ak in bk) or (len(bk) >= 3 and bk in ak)


def _pair_score(left, right):
    """Unordered two-team match score: 0, 1, or 2."""
    if len(left) < 2 or len(right) < 2:
        return 0
    direct = int(_team_match(left[0], right[0])) + int(_team_match(left[1], right[1]))
    swapped = int(_team_match(left[0], right[1])) + int(_team_match(left[1], right[0]))
    return max(direct, swapped)


def event_from_lolesports(raw):
    match = raw.get("match") or {}
    teams = match.get("teams") or []
    start = parse_time(raw.get("startTime"))
    return {
        "match_id": str(match.get("id") or raw.get("id") or ""),
        "start_time": start,
        "state": raw.get("state"),
        "league": (raw.get("league") or {}).get("name") or "",
        "league_slug": (raw.get("league") or {}).get("slug") or "",
        "teams": [t.get("name") or t.get("code") or "" for t in teams[:2]],
        "team_codes": [t.get("code") or "" for t in teams[:2]],
        "best_of": (match.get("strategy") or {}).get("count"),
    }


def extract_events(*payloads):
    events = []
    seen = set()
    for payload in payloads:
        for raw in payload.get("data", {}).get("schedule", {}).get("events", []) if payload else []:
            if not raw.get("match"):
                continue
            ev = event_from_lolesports(raw)
            if not ev["match_id"] or ev["match_id"] in seen:
                continue
            seen.add(ev["match_id"])
            events.append(ev)
    return events


def _fetch_json(path):
    req = urllib.request.Request(f"{LOLESPORTS}{path}", headers=HEADERS)
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


def fetch_events():
    live = None
    sched = None
    try:
        live = _fetch_json("/getLive?hl=en-US")
    except Exception:
        pass
    try:
        sched = _fetch_json("/getSchedule?hl=en-US")
    except Exception:
        pass
    return extract_events(live, sched)


def match_kalshi_event(event_ticker, start_utc, kalshi_teams, schedule_events,
                       tolerance_minutes=120):
    """Return a conservative match result for one Kalshi event.

    Status is:
      matched   -> exactly one strong candidate
      ambiguous -> more than one strong candidate
      unmatched -> no strong candidate
    """
    start = parse_time(start_utc)
    candidates = []
    for ev in schedule_events:
        ev_start = parse_time(ev.get("start_time"))
        if start is None or ev_start is None:
            delta_min = None
        else:
            delta_min = abs((ev_start - start).total_seconds()) / 60.0
        team_score = _pair_score(kalshi_teams, ev.get("teams") or [])
        time_score = 0
        if delta_min is not None:
            if delta_min <= 20:
                time_score = 2
            elif delta_min <= tolerance_minutes:
                time_score = 1
        score = team_score * 10 + time_score
        if team_score or time_score:
            candidates.append({
                "match_id": ev.get("match_id"),
                "teams": ev.get("teams") or [],
                "league": ev.get("league") or "",
                "state": ev.get("state"),
                "start_time": ev_start.isoformat() if ev_start else None,
                "best_of": ev.get("best_of"),
                "time_delta_minutes": None if delta_min is None else round(delta_min, 1),
                "team_score": team_score,
                "score": score,
            })
    candidates.sort(key=lambda c: (-c["score"], c["time_delta_minutes"] is None,
                                   c["time_delta_minutes"] or 99999))
    strong = [
        c for c in candidates
        if c["team_score"] == 2
        and (c["time_delta_minutes"] is None or c["time_delta_minutes"] <= tolerance_minutes)
    ]
    base = {
        "event_ticker": event_ticker,
        "kalshi_teams": list(kalshi_teams),
        "status": "unmatched",
        "reason": "no schedule candidate matched both teams within tolerance",
        "match": None,
        "candidates": candidates[:5],
    }
    if len(strong) == 1:
        return {**base, "status": "matched", "reason": "both teams and kickoff matched",
                "match": strong[0]}
    if len(strong) > 1:
        return {**base, "status": "ambiguous",
                "reason": f"{len(strong)} schedule candidates matched strongly"}
    if candidates:
        best = candidates[0]
        return {**base, "reason": (
            f"best candidate only scored teams={best['team_score']} "
            f"delta={best['time_delta_minutes']}m"
        )}
    return base


def format_match_result(result):
    head = f"{result['event_ticker']}: {result['status'].upper()} - {result['reason']}"
    lines = [head, f"  Kalshi: {' vs '.join(result.get('kalshi_teams') or [])}"]
    if result.get("match"):
        m = result["match"]
        lines.append(
            f"  Match : {' vs '.join(m.get('teams') or [])}  "
            f"{m.get('league') or ''}  {m.get('start_time') or ''}  "
            f"id={m.get('match_id')}"
        )
    for cand in result.get("candidates", [])[:3]:
        lines.append(
            f"  cand  : score={cand['score']} teams={cand['team_score']} "
            f"delta={cand['time_delta_minutes']}m "
            f"{' vs '.join(cand.get('teams') or [])} "
            f"{cand.get('league') or ''} id={cand.get('match_id')}"
        )
    return "\n".join(lines)


def build_kalshi_schedule_matches(client, slate, schedule_events=None):
    """Return event_ticker -> match result for a Kalshi slate."""
    events = fetch_events() if schedule_events is None else schedule_events
    out = {}
    for start, event_ticker in slate:
        try:
            markets = client.event_markets(event_ticker)
        except Exception as e:
            out[event_ticker] = {
                "event_ticker": event_ticker,
                "kalshi_teams": [],
                "status": "unmatched",
                "reason": f"could not load Kalshi markets: {e}",
                "match": None,
                "candidates": [],
            }
            continue
        labels = [m.get("yes_sub_title") or m.get("subtitle") or "" for m in markets]
        out[event_ticker] = match_kalshi_event(event_ticker, start, labels, events)
    return out
