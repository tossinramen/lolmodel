import json
import os
import re
from itertools import combinations, product

import numpy as np
from fastapi import FastAPI, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.dirname(SCRIPT_DIR)

ART = os.path.join(ROOT_DIR, "dota_model", "artifacts")
DATA_DIR = os.path.join(ROOT_DIR, "dota-data")


def load(name, default=None):
    path = os.path.join(ART, name)
    if not os.path.exists(path):
        if default is not None:
            return default
        raise FileNotFoundError(f"Missing artifact {path} - run dota_model.py first")
    with open(path, encoding="utf-8") as f:
        return json.load(f)


heroes = {int(k): v for k, v in load("heroes.json").items()}
hero_stats = load("hero_stats.json")
HERO_WR = {int(k): v for k, v in hero_stats["hero_wr"].items()}
PRESENCE = {int(k): v for k, v in hero_stats["presence"].items()}
SYNERGY = load("synergy.json")          
COUNTERS = load("counters.json")         
PLAYER_STATS = load("player_stats.json")  
TEAMS = load("teams.json")              
ROSTERS = load("rosters.json", {})        
ROSTERS_NAMED = load("rosters_named.json", {})  
TEAM_WR = load("team_wr.json", {})
PLAYER_ELO = load("player_elo.json", {})
TEAM_FORM = load("team_form.json", {})
H2H = load("h2h.json", {})
ALIASES = load("team_aliases.json", {})
LR = load("lr_model.json")

N_DRAFT = LR.get("n_draft", 7)
N_FEAT = len(LR.get("features", []))
ELO_BASE = LR.get("elo_base", 1500.0)
ELO_SPREAD = LR.get("elo_spread", 400.0)


SOLOQ = {}
sq_path = os.path.join(DATA_DIR, "soloq_matchups.json")
if os.path.exists(sq_path):
    with open(sq_path, encoding="utf-8") as f:
        raw = json.load(f)
    for a, row in raw.items():
        SOLOQ[int(a)] = {int(b): (w + 0.5 * 100) / (g + 100)
                         for b, (w, g) in row.items() if g >= 50}

lgbm = lgbm_draft = None
try:
    import joblib
    if os.path.exists(os.path.join(ART, "lgbm.joblib")):
        lgbm = joblib.load(os.path.join(ART, "lgbm.joblib"))
    if os.path.exists(os.path.join(ART, "lgbm_draft.joblib")):
        lgbm_draft = joblib.load(os.path.join(ART, "lgbm_draft.joblib"))
except Exception as e:  # noqa: BLE001
    print(f"NOTE: could not load LightGBM models ({e}); using LogReg")

# name -> hero id lookup ("Anti-Mage" -> antimage -> id)
def norm_name(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


NAME_TO_ID = {norm_name(v["name"]): hid for hid, v in heroes.items()}


def hero_ids(names):
    out = []
    for n in names:
        hid = NAME_TO_ID.get(norm_name(n))
        if hid is not None:
            out.append(hid)
    return out


def smooth(wins, games, prior=0.5, k=25):
    return (wins + prior * k) / (games + k)


class DraftIn(BaseModel):
    radiant: list[str] = []
    dire: list[str] = []
    radiantTeam: str | None = None
    direTeam: str | None = None


class SlotsIn(BaseModel):
    radiant: list[str | None] = [None] * 5
    dire: list[str | None] = [None] * 5
    radiantTeam: str | None = None
    direTeam: str | None = None


app = FastAPI(title="Dota Draft Model API")
app.add_middleware(CORSMiddleware, allow_origins=["*"],
                   allow_methods=["*"], allow_headers=["*"])


@app.get("/heroes")
def list_heroes():
    return sorted(
        [{"id": h["id"], "name": h["name"], "img": h["img"],
          "icon": h["icon"], "attr": h["attr"], "roles": h["roles"]}
         for h in heroes.values()],
        key=lambda h: h["name"])


@app.get("/teams")
def list_teams():
    return sorted(TEAMS.keys())


@app.get("/roster")
def roster(team: str = Query(...)):
    named = ROSTERS_NAMED.get(team)
    if named:
        return (named + [""] * 5)[:5]
    return ["", "", "", "", ""]


def comfort_for(team, hids):
    """Mean smoothed player-hero winrate for this team's roster on these heroes."""
    pkeys = ROSTERS.get(team or "", [])
    if not pkeys or not hids:
        return 0.5
    vals = []
    for h in hids:
        best = None
        for pk in pkeys:
            ps = PLAYER_STATS.get(f"{pk}|{h}")
            if ps and (best is None or ps[2] > best[2]):
                best = ps
        if best:
            vals.append(best[0])
    return float(np.mean(vals)) if vals else 0.5


def build_features(rad, dire, rt, dt):
    def side_vals(hs):
        if not hs:
            return 0.5, 0.0, 0.5, 0.5, 0.5
        wr = float(np.mean([HERO_WR.get(h, 0.5) for h in hs]))
        pres = float(np.mean([PRESENCE.get(h, 0.0) for h in hs]))
        pairs = [SYNERGY.get(f"{a}|{b}", 0.5)
                 for a, b in combinations(sorted(hs), 2)] or [0.5]
        syn = float(np.mean(pairs))
        pub = float(np.mean([heroes[h]["pub_wr"] for h in hs]))
        hsk = float(np.mean([heroes[h]["hs_wr"] for h in hs]))
        return wr, pres, syn, pub, hsk

    rwr, rpres, rsyn, rpub, rhs = side_vals(rad)
    dwr, dpres, dsyn, dpub, dhs = side_vals(dire)

    cs = []
    for a, b in product(rad, dire):
        v = COUNTERS.get(f"{a}|{b}")
        if v is not None:
            cs.append(v[0] - 0.5)
    counter_score = float(np.mean(cs)) if cs else 0.0

    sq = []
    for a in rad:
        row = SOLOQ.get(a)
        if not row:
            continue
        for b in dire:
            v = row.get(b)
            if v is not None:
                sq.append(v - 0.5)
    soloq_counter = float(np.mean(sq)) if sq else 0.0

    rt = ALIASES.get(rt or "", rt or "")
    dt = ALIASES.get(dt or "", dt or "")
    elo_diff = (TEAMS.get(rt, ELO_BASE)
                - TEAMS.get(dt, ELO_BASE)) / ELO_SPREAD

    def roster_pelo(t):
        pks = [p for p in ROSTERS.get(t, []) if p]
        if not pks:
            return ELO_BASE
        return float(np.mean([PLAYER_ELO.get(p, ELO_BASE) for p in pks]))
    pelo_diff = (roster_pelo(rt) - roster_pelo(dt)) / ELO_SPREAD

    def twr(t):
        v = TEAM_WR.get(t)
        return smooth(v[0], v[1], k=10) if v else 0.5
    team_wr_diff = twr(rt) - twr(dt)

    def form(t):
        v = TEAM_FORM.get(t)
        return smooth(v[0], v[1], k=5) if v else 0.5
    form_diff = form(rt) - form(dt)

    h2h = H2H.get(f"{rt}|{dt}")
    h2h_diff = (smooth(h2h[0], h2h[1], k=6) - 0.5) if h2h else 0.0

    comfort_diff = comfort_for(rt, rad) - comfort_for(dt, dire)

    # select exactly the features (and order) the model was trained with
    vals = {"hero_wr_diff": rwr - dwr, "presence_diff": rpres - dpres,
            "synergy_diff": rsyn - dsyn, "counter_score": counter_score,
            "soloq_counter_score": soloq_counter, "pub_wr_diff": rpub - dpub,
            "hs_wr_diff": rhs - dhs, "elo_diff": elo_diff,
            "pelo_diff": pelo_diff, "team_wr_diff": team_wr_diff,
            "form_diff": form_diff, "h2h_diff": h2h_diff,
            "comfort_diff": comfort_diff}
    return np.array([vals[f] for f in LR["features"]])


def lr_prob(x, draft_only=False):
    coef = np.array(LR["coef"])
    xs = (x - np.array(LR["scaler_mean"])) / np.array(LR["scaler_scale"])
    z = LR["intercept"] + xs[:N_DRAFT] @ coef[:N_DRAFT]
    if not draft_only:
        z += xs[N_DRAFT:] @ coef[N_DRAFT:]
    return 1.0 / (1.0 + np.exp(-float(z)))


@app.post("/predict")
def predict(d: DraftIn):
    rad = hero_ids(d.radiant)
    dire = hero_ids(d.dire)
    if not rad and not dire and not d.radiantTeam and not d.direTeam:
        return {"draftOnly": 0.5, "withTeam": 0.5}

    x = build_features(rad, dire, d.radiantTeam, d.direTeam)

    if lgbm is not None and lgbm_draft is not None:
        p_draft = float(lgbm_draft.predict_proba(
            x[:N_DRAFT].reshape(1, -1))[0, 1])
        p_full = float(lgbm.predict_proba(x.reshape(1, -1))[0, 1])
    else:
        p_draft = lr_prob(x, draft_only=True)
        p_full = lr_prob(x, draft_only=False)

    
    completeness = (len(rad) + len(dire)) / 10.0
    shrink = 0.35 + 0.65 * completeness

    def sq_(p):
        return round(0.5 + (p - 0.5) * shrink, 4)

    return {"draftOnly": sq_(p_draft), "withTeam": sq_(p_full),
            
            "expDuration": None, "expKills": None,
            "expRadiantKills": None, "expDireKills": None,
            "features": dict(zip(LR["features"], x.round(4).tolist()))}


@app.post("/slotstats")
def slotstats(d: SlotsIn):
    def side(champs, opp_champs, team):
        pkeys = ROSTERS.get(team or "", [""] * 5)
        named = ROSTERS_NAMED.get(team or "", [""] * 5)
        opp_ids = hero_ids([c for c in opp_champs if c])
        out = []
        for i in range(5):
            info = {"player": (named[i] if i < len(named) else "") or None}
            c = champs[i]
            hid = NAME_TO_ID.get(norm_name(c)) if c else None
            pk = pkeys[i] if i < len(pkeys) else ""
            if hid is not None and pk:
                ps = PLAYER_STATS.get(f"{pk}|{hid}")
                if ps:
                    info["playerWr"], info["playerGames"] = ps[1], ps[2]
            if hid is not None and opp_ids:
                ws, gs = [], 0
                for o in opp_ids:
                    v = COUNTERS.get(f"{hid}|{o}")
                    if v:
                        ws.append(v[0]); gs += v[1]
                if ws:
                    info["muWr"] = round(float(np.mean(ws)), 4)
                    info["muGames"] = gs
            out.append(info)
        return out

    return {"radiant": side(d.radiant, d.dire, d.radiantTeam),
            "dire": side(d.dire, d.radiant, d.direTeam)}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=8001)