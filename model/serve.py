import json
import os
import re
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
teams = load("teams.json")                
rosters = load("rosters.json")
roles_map = load("roles.json")
year_stats = load("year_stats.json")["stats"]
lr = load("lr_model.json")
N_DRAFT = lr.get("n_draft", 4)
ELO_BASE = lr.get("elo_base", 1500.0)
ELO_SPREAD = lr.get("elo_spread", 400.0)

lgbm = lgbm_draft = None
if os.path.exists(os.path.join(ART, "lgbm.joblib")):
    lgbm = joblib.load(os.path.join(ART, "lgbm.joblib"))
if os.path.exists(os.path.join(ART, "lgbm_draft.joblib")):
    lgbm_draft = joblib.load(os.path.join(ART, "lgbm_draft.joblib"))

ALIASES = {"nunuwillump": "nunu", "wukong": "monkeyking",
           "renataglasc": "renata"}

def norm(name: str) -> str:
    key = re.sub(r"[^a-z]", "", (name or "").lower())
    return ALIASES.get(key, key)

# comfort (smoothed) derived from raw player stats, same k as training
comfort = {k: (v[0] * v[1] + 0.5 * 15) / (v[1] + 15)
           for k, v in player_stats.items()}

ROLE_ORDER = ["top", "jng", "mid", "bot", "sup"]

class DraftIn(BaseModel):
    blue: list[str] = []
    red: list[str] = []
    blueTeam: str | None = None
    redTeam: str | None = None

class SlotsIn(BaseModel):
    blue: list[str | None] = [None] * 5   # champion name per slot (B1..B5)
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
    wr = np.mean([champ_stats["champ_wr"].get(c, 0.5) for c in champs]) if champs else 0.5
    pairs = [synergy.get(f"{a}|{b}", 0.5)
             for a, b in combinations(sorted(champs), 2)] or [0.5]
    syn = float(np.mean(pairs))
    prio = np.nanmean([year_stats.get(c, {}).get("prio") or np.nan
                       for c in champs]) if champs else np.nan
    comf = 0.5
    if team in rosters and champs:
        role_assign = assign_roles(champs)
        vals = []
        for i, r in enumerate(ROLE_ORDER):
            if r in role_assign and rosters[team][i]:
                key = f"{rosters[team][i].strip().lower()}|{role_assign[r]}"
                vals.append(comfort.get(key, 0.5))
        if vals:
            comf = float(np.mean(vals))
    return wr, syn, np.nan_to_num(prio), comf

def lr_prob(xs, draft_only=False):
    coef = np.array(lr["coef"])
    z = lr["intercept"] + xs[:N_DRAFT] @ coef[:N_DRAFT]
    if not draft_only:
        z += xs[N_DRAFT:] @ coef[N_DRAFT:]
    return 1.0 / (1.0 + np.exp(-float(z)))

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

    bwr, bsyn, bprio, bcomf = side_features(blue, d.blueTeam)
    rwr, rsyn, rprio, rcomf = side_features(red, d.redTeam)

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

    x = np.array([bwr - rwr, bsyn - rsyn, counter_score,
                  bprio - rprio, elo_diff, bcomf - rcomf])
    xs = (x - np.array(lr["scaler_mean"])) / np.array(lr["scaler_scale"])


    completeness = (len(blue) + len(red)) / 10.0
    shrink = 0.35 + 0.65 * completeness
    def sq(p):
        return round(0.5 + (p - 0.5) * shrink, 4)

    if lgbm is not None and lgbm_draft is not None:
        p_draft = float(lgbm_draft.predict_proba(
            x[:N_DRAFT].reshape(1, -1))[0, 1])
        p_full = float(lgbm.predict_proba(x.reshape(1, -1))[0, 1])
    else:
        p_draft = lr_prob(xs, draft_only=True)
        p_full = lr_prob(xs, draft_only=False)

    return {"draftOnly": sq(p_draft), "withTeam": sq(p_full),
            "features": dict(zip(lr["features"], x.round(4).tolist()))}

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