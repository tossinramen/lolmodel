"""Inspect the model's current Elo ratings and how much they move a pick.

Usage (from repo root):
    python model/show_elo.py              # rating table + Elo-gap effect curves
    python model/show_elo.py T1 GenG      # head-to-head team-only breakdown

Team names in head-to-head mode are matched case-insensitively as
substrings, so "python model/show_elo.py t1 gen" works.
"""
import json
import os
import sys

import joblib
import numpy as np

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

ART = os.path.join(os.path.dirname(os.path.abspath(__file__)), "artifacts")


def load(name):
    with open(os.path.join(ART, name)) as f:
        return json.load(f)


teams = load("teams.json")
pelo = load("pelo.json")
rosters = load("rosters.json")
form_tbl = load("form.json")
h2h_tbl = load("h2h.json")
lr = load("lr_model.json")

FEATURES = lr["features"]
ELO_SPREAD = lr.get("elo_spread", 400.0)
ELO_BASE = lr.get("elo_base", 1500.0)
IDX = {f: i for i, f in enumerate(FEATURES)}

lgbm = None
if os.path.exists(os.path.join(ART, "lgbm.joblib")):
    lgbm = joblib.load(os.path.join(ART, "lgbm.joblib"))


def smooth(w, n, k):
    return (w + 0.5 * k) / (n + k)


def lr_prob(x):
    xs = (x - np.array(lr["scaler_mean"])) / np.array(lr["scaler_scale"])
    z = lr["intercept"] + xs @ np.array(lr["coef"])
    return 1.0 / (1.0 + np.exp(-z))


def ens_prob(x):
    p1 = lr_prob(x)
    if lgbm is None:
        return p1
    p2 = float(lgbm.predict_proba(x.reshape(1, -1))[0, 1])
    eps = 1e-6
    z = (np.log(np.clip(p1, eps, 1 - eps) / np.clip(1 - p1, eps, 1 - eps))
         + np.log(np.clip(p2, eps, 1 - eps) / np.clip(1 - p2, eps, 1 - eps))) / 2
    return 1.0 / (1.0 + np.exp(-z))


def roster_pelo(team):
    ros = [p.strip().lower() for p in rosters.get(team, []) if p]
    if not ros:
        return None
    return float(np.mean([pelo.get(p, ELO_BASE) for p in ros]))


def form_wr(team):
    w, n = form_tbl.get(team, [0.0, 0.0])
    return smooth(w, n, 10)


def effect_table(feat, gaps, scale_by_spread=True):
    print(f"\n  {'gap':>6}  {'LR prob':>8}  {'ensemble':>9}  {'vs even':>8}")
    x0 = np.zeros(len(FEATURES))
    base = ens_prob(x0)
    for g in gaps:
        x = np.zeros(len(FEATURES))
        x[IDX[feat]] = g / ELO_SPREAD if scale_by_spread else g
        p = ens_prob(x)
        print(f"  {g:>6}  {lr_prob(x):>8.1%}  {p:>9.1%}  {p - base:>+7.1%}")


def main_table():
    print(f"CURRENT TEAM RATINGS  (snapshot: {lr.get('snapshot_date', '?')})")
    print(f"{'#':>3}  {'team':<28}{'team elo':>9}{'avg pelo':>10}"
          f"{'form':>7}")
    print("-" * 60)
    rows = []
    for t, e in teams.items():
        rp = roster_pelo(t)
        rows.append((t, e, rp, form_wr(t)))
    rows.sort(key=lambda r: -(r[2] if r[2] is not None else 0))
    for i, (t, e, rp, fw) in enumerate(rows, 1):
        rps = f"{rp:9.1f}" if rp is not None else "        -"
        print(f"{i:>3}  {t:<28}{e:>9.1f} {rps}{fw:>7.1%}")

    print("\n(sorted by avg pelo - the model's strongest feature; team elo")
    print(" barely matters: perm importance 0.0027 vs 0.0350 for pelo)")

    print("\nEFFECT OF A TEAM-ELO GAP (all other features even, blue ahead)")
    effect_table("elo_diff", [0, 25, 50, 100, 150, 200, 300])

    print("\nEFFECT OF AN AVG PLAYER-ELO (pelo) GAP (all else even)")
    effect_table("pelo_diff", [0, 25, 50, 100, 150, 200, 300])

    print("\nNote: serve.py shrinks probabilities toward 50% until champs are")
    print("picked (empty draft keeps only 35% of the edge shown above).")


def find_team(q):
    ql = q.strip().lower()
    exact = [t for t in teams if t.lower() == ql]
    if exact:
        return exact[0]
    subs = [t for t in teams if ql in t.lower()]
    if len(subs) == 1:
        return subs[0]
    if not subs:
        sys.exit(f"No team matching '{q}'. Try: python model/show_elo.py")
    sys.exit(f"'{q}' is ambiguous: {subs}")


def matchup(a, b):
    ta, tb = find_team(a), find_team(b)
    pa, pb = roster_pelo(ta) or ELO_BASE, roster_pelo(tb) or ELO_BASE
    h2h_w, h2h_n = h2h_tbl.get(f"{ta}|{tb}", [0.0, 0.0])

    x = np.zeros(len(FEATURES))
    x[IDX["elo_diff"]] = (teams[ta] - teams[tb]) / ELO_SPREAD
    x[IDX["pelo_diff"]] = (pa - pb) / ELO_SPREAD
    x[IDX["form_diff"]] = form_wr(ta) - form_wr(tb)
    x[IDX["h2h_diff"]] = smooth(h2h_w, h2h_n, 6) - 0.5

    print(f"{'':<12}{ta:>24}{tb:>24}")
    print("-" * 60)
    print(f"{'team elo':<12}{teams[ta]:>24.1f}{teams[tb]:>24.1f}")
    print(f"{'avg pelo':<12}{pa:>24.1f}{pb:>24.1f}")
    print(f"{'form':<12}{form_wr(ta):>24.1%}{form_wr(tb):>24.1%}")
    print(f"{'h2h':<12}  {ta} beat {tb} in {smooth(h2h_w, h2h_n, 6):.1%} "
          f"(decayed n={h2h_n:.1f}, k=6 smoothing)")

    mean = np.array(lr["scaler_mean"])
    scale = np.array(lr["scaler_scale"])
    coef = np.array(lr["coef"])
    contrib = coef * (x - mean) / scale
    x0 = np.zeros(len(FEATURES))
    base_contrib = coef * (x0 - mean) / scale
    print(f"\nLR logit contributions vs an even match "
          f"(+ favors {ta}, on blue side):")
    order = np.argsort(-np.abs(contrib - base_contrib))
    for i in order:
        d = contrib[i] - base_contrib[i]
        if abs(d) < 1e-9:
            continue
        print(f"  {FEATURES[i]:<16}{d:>+8.3f}")

    p = ens_prob(x)
    print(f"\nTeam-only win prob ({ta} on blue, no draft): "
          f"LR {lr_prob(x):.1%}  ensemble {p:.1%}")
    print(f"As served with an empty draft (0.35 shrink): "
          f"{0.5 + (p - 0.5) * 0.35:.1%}")


if __name__ == "__main__":
    if len(sys.argv) == 3:
        matchup(sys.argv[1], sys.argv[2])
    else:
        main_table()
