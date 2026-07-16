import json
import os
import re
import time
import urllib.request
import uuid
from itertools import combinations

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
player_stats = load("player_stats.json")  
comfort_tbl = load("comfort.json")         
teams = load("teams.json")
pelo = load("pelo.json")
form_tbl = load("form.json")
h2h_tbl = load("h2h.json")
rosters = load("rosters.json")
roles_map = load("roles.json")
lr = load("lr_model.json")
N_DRAFT = lr.get("n_draft", 3)
ELO_BASE = lr.get("elo_base", 1500.0)
ELO_SPREAD = lr.get("elo_spread", 400.0)
COMFORT_K = lr.get("comfort_k", 15)

lgbm = lgbm_draft = None
if os.path.exists(os.path.join(ART, "lgbm.joblib")):
    lgbm = joblib.load(os.path.join(ART, "lgbm.joblib"))
if os.path.exists(os.path.join(ART, "lgbm_draft.joblib")):
    lgbm_draft = joblib.load(os.path.join(ART, "lgbm_draft.joblib"))

# kills / game-length projections (train with model/train_projections.py)
pace = kills_model = length_model = None
if os.path.exists(os.path.join(ART, "pace.json")):
    pace = load("pace.json")
    kills_model = joblib.load(os.path.join(ART, "lgbm_kills.joblib"))
    length_model = joblib.load(os.path.join(ART, "lgbm_length.joblib"))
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
    blueTeam: str | None = None
    redTeam: str | None = None

class SlotsIn(BaseModel):
    blue: list[str | None] = [None] * 5   
    red: list[str | None] = [None] * 5
    blueTeam: str | None = None
    redTeam: str | None = None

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

def side_features(champs, team):
    """(champ_wr, synergy, comfort, champ_exp, player_elo) for one side."""
    wr = np.mean([champ_stats["champ_wr"].get(c, 0.5)
                  for c in champs]) if champs else 0.5
    pairs = [synergy.get(f"{a}|{b}", 0.5)
             for a, b in combinations(sorted(champs), 2)] or [0.5]
    syn = float(np.mean(pairs))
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
    return wr, syn, comf, cexp, pel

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
    p_gb = float(m.predict_proba(xv.reshape(1, -1))[0, 1])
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
    return rosters.get(team, ["", "", "", "", ""])

@app.get("/roles")
def roles():
    return roles_map

@app.post("/predict")
def predict(d: DraftIn):
    blue = [norm(c) for c in d.blue if c]
    red = [norm(c) for c in d.red if c]
    if not blue and not red and not d.blueTeam and not d.redTeam:
        return {"draftOnly": 0.5, "withTeam": 0.5, "note": "empty draft"}

    bwr, bsyn, bcomf, bexp, bpelo = side_features(blue, d.blueTeam)
    rwr, rsyn, rcomf, rexp, rpelo = side_features(red, d.redTeam)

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

    elo_diff = (teams.get(d.blueTeam or "", ELO_BASE)
                - teams.get(d.redTeam or "", ELO_BASE)) / ELO_SPREAD
    h2h_w, h2h_n = h2h_tbl.get(f"{d.blueTeam}|{d.redTeam}", [0.0, 0.0])

    x = np.array([bwr - rwr, bsyn - rsyn, counter_score,
                  elo_diff, bcomf - rcomf, (bpelo - rpelo) / ELO_SPREAD,
                  team_form(d.blueTeam) - team_form(d.redTeam),
                  smooth(h2h_w, h2h_n, 6) - 0.5, bexp - rexp])

    completeness = (len(blue) + len(red)) / 10.0
    shrink = 0.35 + 0.65 * completeness
    def sq(p):
        return round(0.5 + (p - 0.5) * shrink, 4)

    p_draft = ensemble_prob(x, draft_only=True)
    p_full = ensemble_prob(x, draft_only=False)

    return {"draftOnly": sq(p_draft), "withTeam": sq(p_full),
            "features": dict(zip(lr["features"], x.round(4).tolist())),
            **project(blue, red, d.blueTeam, d.redTeam)}

@app.post("/slotstats")
def slotstats(d: SlotsIn):
    def side(champs, opp_champs, team):
        ros = rosters.get(team or "", ["", "", "", "", ""])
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
                mu = counters_full.get(f"{c}|{o}")
                if mu:
                    info["muWr"], info["muGd15"], info["muGames"] = mu
                else:
                    mu = counters_full.get(f"{o}|{c}")
                    if mu:
                        info["muWr"] = round(1 - mu[0], 4)
                        info["muGd15"] = -mu[1] if mu[1] is not None else None
                        info["muGames"] = mu[2]
            out.append(info)
        return out

    return {"blue": side(d.blue, d.red, d.blueTeam),
            "red": side(d.red, d.blue, d.redTeam)}
