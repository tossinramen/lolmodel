"""Win rate by agreement between the (leakage-free) model, Sunshine, and karl,
on games all three had a pick for.

pick = which side (blue/red) each backer chose:
  model  -> P(blue) > 0.5
  whale  -> the side they bet the most on that game
With 2 outcomes and 3 pickers, at least two always agree, so every shared game
is either unanimous or an exactly-two-agree split.

Run:  python scripts/whale_agreement.py
"""
import json
import sys
from collections import Counter, defaultdict

import numpy as np

sys.path.insert(0, "model")
sys.path.insert(0, "scripts")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from train_model import (load_matches, load_counters, build_features,
                         fit_models, predict_ens, TEST_YEAR)
import whale_analysis as wa


def wr(picks_win):
    """picks_win: list of bools (did the agreed side win)."""
    n = len(picks_win)
    return (sum(picks_win), n, 100 * sum(picks_win) / n if n else 0.0)


def main():
    # leakage-free model predictions
    print("Training leakage-free model (<2026) ...")
    games = load_matches()
    counters, _ = load_counters()
    X, y, _ = build_features(games, counters, region_aware=True)
    yrs = np.array([g["year"] for g in games])
    tr, te = yrs < TEST_YEAR, yrs >= TEST_YEAR
    sc, lr, gb = fit_models(X[tr], y[tr], yrs[tr])
    _, _, p_full = predict_ens(sc, lr, gb, X[te])
    pred = {}
    for j, i in enumerate(np.where(te)[0]):
        g = games[i]
        pred[str(g["gameid"])] = {
            "model": "blue" if p_full[j] > 0.5 else "red",
            "winner": "blue" if g["blue_win"] else "red",
        }

    # match whale bets, collect each whale's per-game side votes
    data = json.load(open("data/whale-track.json", encoding="utf-8"))
    buys = [x for x in data if wa.is_lol(x) and (x.get("side") or "").upper() == "BUY"]
    by_date = wa.load_games()
    votes = defaultdict(lambda: defaultdict(Counter))  # gid -> whale -> side counts
    for b in buys:
        g = wa.match_bet(b, by_date)
        if g is None:
            continue
        gid = str(g["gameid"])
        side = "blue" if wa.team_eq(b.get("outcome"), g["blue"]) else "red"
        votes[gid][b.get("whale")][side] += 1

    def whale_side(gid, whale):
        c = votes.get(gid, {}).get(whale)
        return c.most_common(1)[0][0] if c else None

    # games all three picked
    rows = []
    for gid, p in pred.items():
        s = whale_side(gid, "Sunshine")
        k = whale_side(gid, "karlanthonytowns")
        if s is None or k is None:
            continue
        rows.append((p["model"], s, k, p["winner"]))
    print(f"\nGames all 3 had a pick on: {len(rows)}\n")

    all3, sk, km, sm, split = [], [], [], [], []
    for m, s, k, w in rows:
        if m == s == k:
            all3.append(m == w)
        elif s == k and m != s:          # only Sunshine + karl
            sk.append(s == w)
        elif k == m and s != k:          # only karl + model
            km.append(k == w)
        elif s == m and k != s:          # only Sunshine + model
            sm.append(s == w)

    def line(label, res):
        c, n, pct = wr(res)
        print(f"  {label:<34} {c}/{n} = {pct:.1f}%" if n else f"  {label:<34} (no games)")

    print("WIN RATE OF THE AGREED PICK")
    line("All 3 agree (model+Sun+karl)", all3)
    line("Only Sunshine + karl agree", sk)
    line("Only karl + model agree", km)
    line("Only Sunshine + model agree", sm)
    print()

    # for context: each backer's solo pick accuracy on this shared set
    m_acc = [m == w for m, s, k, w in rows]
    s_acc = [s == w for m, s, k, w in rows]
    k_acc = [k == w for m, s, k, w in rows]
    print("For context, on these same shared games:")
    line("model pick accuracy", m_acc)
    line("Sunshine pick accuracy", s_acc)
    line("karl pick accuracy", k_acc)


if __name__ == "__main__":
    main()
