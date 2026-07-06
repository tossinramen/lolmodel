"""
Prediction API for the draft site.
Run from LOLMODEL root:  uvicorn model.serve:app --reload --port 8000
(after running train_model.py once to create model/artifacts/)

POST /predict
  { "blue": ["Aatrox", ...], "red": ["K'Sante", ...],
    "blueTeam": "T1", "redTeam": "Gen.G" }        # teams optional
GET /teams   -> list of known team names for the UI dropdown
"""

import json
import os
import re
from itertools import combinations

import numpy as np
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

ART = os.path.join(os.path.dirname(__file__), "artifacts")

def load(name):
    with open(os.path.join(ART, name)) as f:
        return json.load(f)

champ_stats = load("champ_stats.json")
synergy = load("synergy.json")
counters = load("counters.json")
teams = load("teams.json")
roles_map = load("roles.json")
year_stats = load("year_stats.json")["stats"]
lr = load("lr_model.json")

ALIASES = {"nunuwillump": "nunu", "wukong": "monkeyking",
           "renataglasc": "renata"}

def norm(name: str) -> str:
    key = re.sub(r"[^a-z]", "", name.lower())
    return ALIASES.get(key, key)

ROLE_ORDER = ["top", "jng", "mid", "bot", "sup"]

class DraftIn(BaseModel):
    blue: list[str] = []
    red: list[str] = []
    blueTeam: str | None = None
    redTeam: str | None = None

app = FastAPI(title="LoL Draft Predictor")
app.add_middleware(CORSMiddleware, allow_origins=["*"],
                   allow_methods=["*"], allow_headers=["*"])

def assign_roles(champs):
    """Greedy role assignment by each champion's most common pro role."""
    out, taken = {}, set()
    scored = sorted(champs, key=lambda c: roles_map.get(c, "") == "", )
    for c in scored:
        r = roles_map.get(c)
        if r and r not in taken:
            out[r] = c
            taken.add(r)
        else:
            for r2 in ROLE_ORDER:
                if r2 not in taken:
                    out[r2] = c
                    taken.add(r2)
                    break
    return out

def side_features(champs):
    wr = np.mean([champ_stats["champ_wr"].get(c, 0.5) for c in champs]) if champs else 0.5
    pres = np.mean([champ_stats["presence"].get(c, 0.0) for c in champs]) if champs else 0.0
    pairs = [synergy.get(f"{a}|{b}", 0.5)
             for a, b in combinations(sorted(champs), 2)] or [0.5]
    syn = float(np.mean(pairs))
    prio = np.nanmean([year_stats.get(c, {}).get("prio") or np.nan
                       for c in champs]) if champs else np.nan
    gd15 = np.nanmean([year_stats.get(c, {}).get("gd15") or np.nan
                       for c in champs]) if champs else np.nan
    return wr, pres, syn, np.nan_to_num(prio), np.nan_to_num(gd15)

@app.get("/teams")
def list_teams():
    return sorted(teams.keys())

@app.post("/predict")
def predict(d: DraftIn):
    blue = [norm(c) for c in d.blue if c]
    red = [norm(c) for c in d.red if c]
    if not blue and not red:
        return {"blueWinProb": 0.5, "note": "empty draft"}

    bwr, bpres, bsyn, bprio, bgd = side_features(blue)
    rwr, rpres, rsyn, rprio, rgd = side_features(red)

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

    team_diff = (teams.get(d.blueTeam or "", 0.5)
                 - teams.get(d.redTeam or "", 0.5))

    x = np.array([bwr - rwr, bpres - rpres, bsyn - rsyn, counter_score,
                  bprio - rprio, (bgd - rgd) / 100.0, team_diff, 0.0])

    xs = (x - np.array(lr["scaler_mean"])) / np.array(lr["scaler_scale"])
    z = float(np.dot(xs, lr["coef"]) + lr["intercept"])
    prob = 1.0 / (1.0 + np.exp(-z))

    # With a partial draft, shrink confidence toward 50%
    completeness = (len(blue) + len(red)) / 10.0
    prob = 0.5 + (prob - 0.5) * (0.35 + 0.65 * completeness)

    return {"blueWinProb": round(prob, 4),
            "features": dict(zip(
                ["champ_wr_diff", "presence_diff", "synergy_diff",
                 "counter_score", "prio_diff", "gd15_diff",
                 "team_wr_diff", "comfort_diff"], x.round(4).tolist()))}