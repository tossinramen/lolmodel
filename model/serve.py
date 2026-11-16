from __future__ import annotations

import json
import os
import re
import time
import urllib.request
import uuid
from itertools import combinations
from typing import Optional

import joblib
import numpy as np
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

ART = os.path.join(os.path.dirname(__file__), "artifacts")

def load(name):
    with open(os.path.join(ART, name)) as f:
        return json.load(f)

champ_stats = load("champ_stats.json")
synergy = load("synergy.json")
counters = load("counters.json")
counters_full = load("counters_full.json")

# Same-lane Master+ matchups from the lolalytics scrape. Display only - this
# source was measured against counter_score on the 2025 dev year and did not
# beat data/champion_counters.csv, so the model still trains on that one.
try:
    _lola = load("lola_matchups.json")
except FileNotFoundError:
    _lola = {"pairs": {}}
lola_pairs = _lola.get("pairs", {})
lola_meta = {k: _lola.get(k) for k in ("patch", "tier", "scraped_at")}
player_stats = load("player_stats.json")  
comfort_tbl = load("comfort.json")         
teams = load("teams.json")
pelo = load("pelo.json")
form_tbl = load("form.json")
h2h_tbl = load("h2h.json")
rosters = load("rosters.json")
roles_map = load("roles.json")
try:
    last_played = load("last_played.json")
except (OSError, ValueError):
    last_played = {}          # older artifact set; roster staleness unknown
lr = load("lr_model.json")
N_DRAFT = lr.get("n_draft", 3)
ELO_BASE = lr.get("elo_base", 1500.0)
ELO_SPREAD = lr.get("elo_spread", 400.0)
COMFORT_K = lr.get("comfort_k", 15)

def load_joblib(name):
    """Optional model artifact: missing file or unloadable pickle (e.g. a
    lib-version mismatch on a serverless host) degrades to the LR model."""
    path = os.path.join(ART, name)
    if not os.path.exists(path):
        return None
    try:
        return joblib.load(path)
    except Exception:
        return None

lgbm = load_joblib("lgbm.joblib")
lgbm_draft = load_joblib("lgbm_draft.joblib")


pace = kills_model = length_model = None
if os.path.exists(os.path.join(ART, "pace.json")):
    kills_model = load_joblib("lgbm_kills.joblib")
    length_model = load_joblib("lgbm_length.joblib")
    if kills_model is not None and length_model is not None:
        pace = load("pace.json")
team_league = (load("team_league.json")
               if os.path.exists(os.path.join(ART, "team_league.json"))
               else {})

ALIASES = {"nunuwillump": "nunu", "wukong": "monkeyking",
           "renataglasc": "renata"}

def norm(name: str) -> str:
    key = re.sub(r"[^a-z]", "", (name or "").lower())
    return ALIASES.get(key, key)


def _tkey(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


TEAM_BY_KEY = {_tkey(t): t for t in teams}


def resolve_team(name):
    """Map external team names (lolesports, Polymarket) onto artifact keys.

    Exact -> normalized -> unique substring. Returns the input unchanged if
    nothing matches, so lookups fall back to defaults as before."""
    if not name or name in teams:
        return name
    k = _tkey(name)
    if k in TEAM_BY_KEY:
        return TEAM_BY_KEY[k]
    if k:
        cands = [t for kk, t in TEAM_BY_KEY.items()
                 if len(kk) >= 3 and (k in kk or kk in k)]
        if len(cands) == 1:
            return cands[0]
        if cands:
            return min(cands, key=lambda t: abs(len(_tkey(t)) - len(k)))
    return name

def smooth(w, n, k):
    return (w + 0.5 * k) / (n + k)

ROLE_ORDER = ["top", "jng", "mid", "bot", "sup"]

class DraftIn(BaseModel):
    blue: list[str] = []
    red: list[str] = []
    blueTeam: Optional[str] = None
    redTeam: Optional[str] = None
    patch: Optional[str] = None
    # series state before this game (optional; defaults = game 1 of the series)
    gameNum: Optional[int] = None          # 1..5
    seriesScore: Optional[int] = None      # blue team's wins minus red team's wins so far in the series
    prevWinner: Optional[str] = None       # "blue" / "red": which side's team won the previous game

class SlotsIn(BaseModel):
    blue: list[Optional[str]] = [None] * 5
    red: list[Optional[str]] = [None] * 5
    blueTeam: Optional[str] = None
    redTeam: Optional[str] = None

app = FastAPI(title="TahModel API")
app.add_middleware(CORSMiddleware, allow_origins=["*"],
                   allow_methods=["*"], allow_headers=["*"])

def assign_roles(champs):
    out, taken = {}, set()
    scored = sorted(champs, key=lambda c: roles_map.get(c, "") == "")
    for c in scored:
        r = roles_map.get(c)
        if r and r not in taken:
            out[r] = c; taken.add(r)
        else:
            for r2 in ROLE_ORDER:
                if r2 not in taken:
                    out[r2] = c; taken.add(r2)
                    break
    return out

def side_features(champs, team, patch=None, league=None):
    """Draft/team features for one side, ordered by the train artifact names."""
    wr = np.mean([champ_stats["champ_wr"].get(c, 0.5)
                  for c in champs]) if champs else 0.5
    pairs = [synergy.get(f"{a}|{b}", 0.5)
             for a, b in combinations(sorted(champs), 2)] or [0.5]
    syn = float(np.mean(pairs))
    pk = str(patch or champ_stats.get("latest_patch") or "").strip().lower()
    lg = str(league or "").strip().upper()
    patch_wr_tbl = champ_stats.get("patch_champ_wr", {})
    patch_trend_tbl = champ_stats.get("patch_presence_trend", {})
    league_patch_tbl = champ_stats.get("league_patch_champ_wr", {})
    patch_wr = np.mean([patch_wr_tbl.get(f"{pk}|{c}", 0.5)
                        for c in champs]) if champs else 0.5
    patch_trend = np.mean([patch_trend_tbl.get(f"{pk}|{c}", 0.0)
                           for c in champs]) if champs else 0.0
    league_patch_wr = np.mean([
        league_patch_tbl.get(f"{lg}|{pk}|{c}",
                             patch_wr_tbl.get(f"{pk}|{c}", 0.5))
        for c in champs
    ]) if champs else 0.5
    comf, cexp, pel = 0.5, 0.0, ELO_BASE
    ros = rosters.get(team or "")
    if ros:
        players = [p.strip().lower() for p in ros if p]
        if players:
            pel = float(np.mean([pelo.get(p, ELO_BASE) for p in players]))
        if champs:
            role_assign = assign_roles(champs)
            cv, ev = [], []
            for i, r in enumerate(ROLE_ORDER):
                if r in role_assign and ros[i]:
                    key = f"{ros[i].strip().lower()}|{role_assign[r]}"
                    w, n = comfort_tbl.get(key, [0.0, 0.0])
                    cv.append(smooth(w, n, COMFORT_K))
                    ev.append(np.log1p(n))
            if cv:
                comf, cexp = float(np.mean(cv)), float(np.mean(ev))
    return wr, syn, comf, cexp, pel, float(patch_wr), float(patch_trend), float(league_patch_wr)

_TIER_OF = {lg: t for t, lgs in lr.get("tiers", {}).items() for lg in lgs}


def league_tier(league):
    """Same tiers as train_model.TIERS (exported in lr_model.json)."""
    return _TIER_OF.get(str(league or "").strip().upper(), "regional")


def team_form(team):
    w, n = form_tbl.get(team or "", [0.0, 0.0])
    return smooth(w, n, 10)

def logit(p, eps=1e-6):
    p = np.clip(p, eps, 1 - eps)
    return np.log(p / (1 - p))

def lr_prob(x, draft_only=False):
    if draft_only:
        xs = ((x[:N_DRAFT] - np.array(lr["scaler_mean_draft"]))
              / np.array(lr["scaler_scale_draft"]))
        z = lr["intercept_draft"] + xs @ np.array(lr["coef_draft"])
    else:
        xs = (x - np.array(lr["scaler_mean"])) / np.array(lr["scaler_scale"])
        z = lr["intercept"] + xs @ np.array(lr["coef"])
    return 1.0 / (1.0 + np.exp(-float(z)))

def ensemble_prob(x, draft_only=False):
    p_lr = lr_prob(x, draft_only)
    m = lgbm_draft if draft_only else lgbm
    if m is None:
        return p_lr
    xv = x[:N_DRAFT] if draft_only else x
    try:
        p_gb = float(m.predict_proba(xv.reshape(1, -1))[0, 1])
    except Exception:
        return p_lr
    return float(1 / (1 + np.exp(-(logit(p_lr) + logit(p_gb)) / 2)))

def project(blue, red, blue_team, red_team):
    """Projected kills per side + game length from the pace regressors."""
    if pace is None:
        return {}
    lg = (team_league.get(blue_team or "")
          or team_league.get(red_team or "") or "")
    lk = pace["league_k"].get(lg, pace["global_k"])
    ll = pace["league_len"].get(lg, pace["global_len"])

    def champ_mean(tbl, champs, dflt):
        vals = [tbl.get(c, dflt) for c in champs]
        return float(np.mean(vals)) if vals else dflt

    bck = champ_mean(pace["champ_k"], blue, lk / 2)
    rck = champ_mean(pace["champ_k"], red, lk / 2)
    bkf = pace["team_kf"].get(blue_team or "", lk / 2)
    bka = pace["team_ka"].get(blue_team or "", lk / 2)
    rkf = pace["team_kf"].get(red_team or "", lk / 2)
    rka = pace["team_ka"].get(red_team or "", lk / 2)
    xb = [bck, rck, bkf, bka, rkf, rka, lk, 1.0]
    xr = [rck, bck, rkf, rka, bkf, bka, lk, 0.0]
    bk = float(kills_model.predict(np.array([xb]))[0])
    rk = float(kills_model.predict(np.array([xr]))[0])

    xl = [champ_mean(pace["champ_len"], blue, ll),
          champ_mean(pace["champ_len"], red, ll),
          pace["team_len"].get(blue_team or "", ll),
          pace["team_len"].get(red_team or "", ll), ll]
    dur = float(length_model.predict(np.array([xl]))[0])

    return {"expDuration": round(dur, 2),
            "expKills": round(bk + rk, 1),
            "expBlueKills": round(bk, 1),
            "expRedKills": round(rk, 1)}


@app.get("/teams")
def list_teams():
    return sorted(teams.keys())

@app.get("/roster")
def roster(team: str = Query(...)):
    return rosters.get(resolve_team(team) or "", ["", "", "", "", ""])

@app.get("/rosterinfo")
def rosterinfo(team: str = Query(...)):
    """Roster plus when the team last played, so the UI can warn that a team
    which has not played in months may no longer field these players."""
    t = resolve_team(team) or ""
    return {"team": t,
            "players": rosters.get(t, ["", "", "", "", ""]),
            "lastPlayed": last_played.get(t)}

@app.get("/roles")
def roles():
    return roles_map

@app.post("/predict")
def predict(d: DraftIn):
    blue = [norm(c) for c in d.blue if c]
    red = [norm(c) for c in d.red if c]
    if not blue and not red and not d.blueTeam and not d.redTeam:
        return {"draftOnly": 0.5, "withTeam": 0.5, "note": "empty draft"}

    bt, rt = resolve_team(d.blueTeam), resolve_team(d.redTeam)
    league = team_league.get(bt or "") or team_league.get(rt or "") or ""
    patch = d.patch or champ_stats.get("latest_patch")
    bwr, bsyn, bcomf, bexp, bpelo, bpwr, bptr, blpwr = side_features(
        blue, bt, patch=patch, league=league)
    rwr, rsyn, rcomf, rexp, rpelo, rpwr, rptr, rlpwr = side_features(
        red, rt, patch=patch, league=league)

    broles, rroles = assign_roles(blue), assign_roles(red)
    cs = []
    for r in ROLE_ORDER:
        if r in broles and r in rroles:
            a, b = broles[r], rroles[r]
            if f"{a}|{b}" in counters:
                cs.append(counters[f"{a}|{b}"] - 0.5)
            elif f"{b}|{a}" in counters:
                cs.append(0.5 - counters[f"{b}|{a}"])
    counter_score = float(np.mean(cs)) if cs else 0.0

    elo_diff = (teams.get(bt or "", ELO_BASE)
                - teams.get(rt or "", ELO_BASE)) / ELO_SPREAD
    h2h_w, h2h_n = h2h_tbl.get(f"{bt}|{rt}", [0.0, 0.0])

    feature_values = {
        "champ_wr_diff": bwr - rwr,
        "synergy_diff": bsyn - rsyn,
        "counter_score": counter_score,
        "patch_champ_wr_diff": bpwr - rpwr,
        "patch_presence_trend_diff": bptr - rptr,
        "league_patch_champ_wr_diff": blpwr - rlpwr,
        "elo_diff": elo_diff,
        "comfort_diff": bcomf - rcomf,
        "pelo_diff": (bpelo - rpelo) / ELO_SPREAD,
        "form_diff": team_form(bt) - team_form(rt),
        "h2h_diff": smooth(h2h_w, h2h_n, 6) - 0.5,
        "champ_exp_diff": bexp - rexp,
        "series_game": float(min(max(d.gameNum or 1, 1), 5)),
        "series_score_diff": float(d.seriesScore or 0),
        "series_prev_winner": {"blue": 1.0, "red": -1.0}.get(str(d.prevWinner or "").lower(), 0.0),
    }
    tier = league_tier(league)
    for t in lr.get("tier_names", []):
        flag = 1.0 if tier == t else 0.0
        feature_values[f"tier_{t}"] = flag
        for f in lr.get("tier_strength", []):
            feature_values[f"tier_{t}_x_{f}"] = flag * feature_values[f]
    x = np.array([feature_values.get(f, 0.0) for f in lr["features"]])

    completeness = (len(blue) + len(red)) / 10.0
    shrink = 0.35 + 0.65 * completeness
    def sq(p):
        return round(0.5 + (p - 0.5) * shrink, 4)

    p_draft = ensemble_prob(x, draft_only=True)
    p_full = ensemble_prob(x, draft_only=False)

    # recommended bet from the draft-only model once the draft is complete (same tiers as lol-site shared.ts
    # draftUnits): 50-55% 1u, 55-60% 2u, 60-65% 3u, 65-70% 4u, 70%+ 5u; 1u = $1,000
    units = None
    if len(blue) == 5 and len(red) == 5:
        conf = max(p_draft, 1 - p_draft)
        u = 5 if conf >= .70 else 4 if conf >= .65 else 3 if conf >= .60 else 2 if conf >= .55 else 1
        side = "blue" if p_draft >= 0.5 else "red"
        units = {"side": side, "team": bt if side == "blue" else rt, "units": u,
                 "usd": u * 1000, "confidence": round(conf, 4)}

    return {"draftOnly": sq(p_draft), "withTeam": sq(p_full), "units": units,
            "features": dict(zip(lr["features"], x.round(4).tolist())),
            "patch": patch,
            "resolvedTeams": {"blue": bt, "red": rt},
            **project(blue, red, bt, rt)}

@app.post("/slotstats")
def slotstats(d: SlotsIn):
    def side(champs, opp_champs, team):
        ros = rosters.get(resolve_team(team) or "", ["", "", "", "", ""])
        out = []
        for i in range(5):
            info = {"player": ros[i] or None}
            c = norm(champs[i]) if champs[i] else None
            o = norm(opp_champs[i]) if opp_champs[i] else None
            if c and ros[i]:
                ps = player_stats.get(f"{ros[i].strip().lower()}|{c}")
                if ps:
                    info["playerWr"], info["playerGames"] = ps[0], ps[1]
            if c and o:
                pro = counters_full.get(f"{c}|{o}")
                pro_flip = False
                if pro is None:
                    pro = counters_full.get(f"{o}|{c}")
                    pro_flip = pro is not None
                # Gold diff @15 only exists in the pro table, so carry it over
                # even when the win rate comes from the Master+ source.
                gd = None if pro is None else pro[1]
                if gd is not None and pro_flip:
                    gd = -gd

                role = ROLE_ORDER[i]
                lane = lola_pairs.get(f"{c}|{o}|{role}")
                lane_flip = False
                if lane is None:
                    lane = lola_pairs.get(f"{o}|{c}|{role}")
                    lane_flip = lane is not None

                if lane is not None:
                    info["muWr"] = round(1 - lane[0], 4) if lane_flip else lane[0]
                    info["muGames"] = lane[1]
                    info["muGd15"] = gd
                    info["muLane"] = True
                elif pro is not None:
                    info["muWr"] = round(1 - pro[0], 4) if pro_flip else pro[0]
                    info["muGames"] = pro[2]
                    info["muGd15"] = gd
                    info["muLane"] = False
            out.append(info)
        return out

    return {"blue": side(d.blue, d.red, d.blueTeam),
            "red": side(d.red, d.blue, d.redTeam),
            "laneSource": lola_meta}



GAMMA = "https://gamma-api.polymarket.com"
POLY_TAGS = {"lol": "league-of-legends", "dota": "dota-2"}

TRADES_PATH = os.environ.get("TRADES_PATH") or (
    "/tmp/paper_trades.json" if os.environ.get("VERCEL")
    else os.path.join(os.path.dirname(__file__), "paper_trades.json"))
UNIT_USD = 100.0
_poly_cache: dict = {}


def _gamma_get(path):
    req = urllib.request.Request(f"{GAMMA}{path}",
                                 headers={"User-Agent": "tahmodel-paper"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.load(r)


@app.get("/poly/markets")
def poly_markets(game: str = "lol"):
    tag = POLY_TAGS.get(game, POLY_TAGS["lol"])
    now = time.time()
    if tag in _poly_cache and now - _poly_cache[tag][0] < 30:
        return _poly_cache[tag][1]
    try:
        events = _gamma_get(f"/events?tag_slug={tag}&closed=false&limit=100"
                            "&order=startDate&ascending=false")
    except Exception as e: 
        return {"game": game, "markets": [], "error": str(e)}
    out = []
    for ev in events:
        title = ev.get("title", "")
        is_match = (title.lower().startswith(("lol:", "dota 2:"))
                    and "more markets" not in title.lower())
        for m in ev.get("markets", []):
            if m.get("closed"):
                continue
            try:
                outcomes = json.loads(m["outcomes"])
                prices = [float(p) for p in json.loads(m["outcomePrices"])]
            except (KeyError, ValueError, TypeError):
                continue
            question = m.get("question", title)
            h2h = (is_match and len(outcomes) == 2
                   and " vs " in question.lower()
                   and not any(str(o).lower() in ("yes", "no")
                               for o in outcomes))
            out.append({
                "marketId": str(m.get("id")),
                "eventTitle": title,
                "question": question,
                "outcomes": outcomes,
                "prices": prices,
                "isMatch": h2h,
                "gameStartTime": m.get("gameStartTime"),
                "endDate": m.get("endDate"),
                "volume": m.get("volume"),
            })
    payload = {"game": game, "markets": out, "fetchedAt": now}
    _poly_cache[tag] = (now, payload)
    return payload


def _load_trades():
    if os.path.exists(TRADES_PATH):
        with open(TRADES_PATH) as f:
            return json.load(f)
    return {"trades": []}


def _save_trades(db):
    with open(TRADES_PATH, "w") as f:
        json.dump(db, f, indent=1)


def _summary(trades):
    staked = settled_stake = pnl = 0.0
    wins = losses = open_n = 0
    for t in trades:
        usd = t["stakeU"] * UNIT_USD
        staked += usd
        if t["status"] == "won":
            wins += 1
            settled_stake += usd
            pnl += usd * (1.0 / t["price"] - 1.0)
        elif t["status"] == "lost":
            losses += 1
            settled_stake += usd
            pnl -= usd
        elif t["status"] == "open":
            open_n += 1
    return {"n": len(trades), "open": open_n, "wins": wins,
            "losses": losses, "stakedUsd": round(staked, 2),
            "pnlUsd": round(pnl, 2),
            "roi": round(pnl / settled_stake, 4) if settled_stake else 0.0}


class TradeIn(BaseModel):
    marketId: str
    game: str = "lol"
    title: str
    side: str                    
    price: float                
    modelProb: float           
    stakeU: float
    auto: bool = False
    matchId: Optional[str] = None   
    note: Optional[str] = None


@app.post("/paper/trade")
def paper_trade(t: TradeIn):
    if not (0.01 <= t.price <= 0.99) or t.stakeU <= 0 or t.stakeU > 10:
        return {"ok": False, "reason": "bad price or stake"}
    db = _load_trades()
    for tr in db["trades"]:
        if tr["marketId"] == t.marketId and \
                (tr.get("matchId") or "") == (t.matchId or ""):
            return {"ok": False, "reason": "duplicate", "trade": tr}
    trade = {"id": uuid.uuid4().hex[:10],
             "ts": time.strftime("%Y-%m-%d %H:%M:%S"),
             "marketId": t.marketId, "game": t.game, "title": t.title,
             "side": t.side, "price": round(t.price, 4),
             "modelProb": round(t.modelProb, 4),
             "edge": round(t.modelProb - t.price, 4),
             "stakeU": round(t.stakeU, 2), "auto": t.auto,
             "matchId": t.matchId, "note": t.note, "status": "open"}
    db["trades"].append(trade)
    _save_trades(db)
    return {"ok": True, "trade": trade}


class SettleIn(BaseModel):
    id: str
    result: str   


@app.post("/paper/settle")
def paper_settle(s: SettleIn):
    db = _load_trades()
    for tr in db["trades"]:
        if tr["id"] == s.id:
            tr["status"] = s.result if s.result in ("won", "lost", "void") \
                else tr["status"]
            _save_trades(db)
            return {"ok": True, "trade": tr}
    return {"ok": False, "reason": "not found"}


def _auto_settle(db):
    """Settle open trades whose Polymarket market has resolved."""
    changed = False
    for tr in db["trades"]:
        if tr["status"] != "open":
            continue
        try:
            m = _gamma_get(f"/markets/{tr['marketId']}")
        except Exception:
            continue
        if not m.get("closed"):
            continue
        try:
            outcomes = json.loads(m["outcomes"])
            prices = [float(p) for p in json.loads(m["outcomePrices"])]
        except (KeyError, ValueError, TypeError):
            continue
        if tr["side"] not in outcomes:
            continue
        p = prices[outcomes.index(tr["side"])]
        if p >= 0.99:
            tr["status"] = "won"
            changed = True
        elif p <= 0.01:
            tr["status"] = "lost"
            changed = True
    if changed:
        _save_trades(db)


@app.get("/paper/trades")
def paper_trades(settle: bool = True):
    db = _load_trades()
    if settle:
        _auto_settle(db)
    trades = sorted(db["trades"], key=lambda t: t["ts"], reverse=True)
    return {"trades": trades, "summary": _summary(trades),
            "unitUsd": UNIT_USD}
