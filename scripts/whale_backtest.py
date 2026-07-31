"""Leakage-free point-in-time backtest of the model on the games the whales bet.

The exported model is refit on ALL games (incl. 2026), so scoring the whale
games with it is in-sample. Here we instead:
  - build point-in-time features (each game's features use only prior games),
  - train the model on pre-2026 ONLY,
  - predict the 2026 whale games with that model (it never saw their outcomes),
then compare the model's win rate + betting profit to the whales' on the same
games. Uses the actual draft (post-draft read), same as the deployed model.

Run:  python scripts/whale_backtest.py
"""
import json
import sys
import statistics as st

import numpy as np

sys.path.insert(0, "model")
sys.path.insert(0, "scripts")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from train_model import (load_matches, load_counters, build_features,
                         fit_models, predict_ens, TEST_YEAR)
import whale_analysis as wa

EDGE = 0.03   # only bet when model prob beats market price by this


def profit_u(win, price):
    """Flat 1u staked at `price` on a binary market."""
    return (1 - price) / price if win else -1.0


def bettor_stats(picks):
    """picks: list of (win, entry_price). Returns dict of flat-1u results."""
    picks = [(w, p) for (w, p) in picks if 0 < p < 1]
    if not picks:
        return None
    pnl = sum(profit_u(w, p) for w, p in picks)
    wins = sum(1 for w, _ in picks if w)
    return {"n": len(picks), "win": wins / len(picks),
            "pnl_u": pnl, "roi": pnl / len(picks)}


def main():
    # ---------- 1. leakage-free model predictions for 2026 ----------
    print("Building point-in-time features and training on <2026 ...")
    games = load_matches()
    counters, _ = load_counters()
    X, y, _ = build_features(games, counters, region_aware=True)
    yrs = np.array([g["year"] for g in games])
    tr, te = yrs < TEST_YEAR, yrs >= TEST_YEAR
    sc, lr, gb = fit_models(X[tr], y[tr], yrs[tr])
    _, _, p_full = predict_ens(sc, lr, gb, X[te])

    pred = {}   # gameid -> (P(blue win), blue_win)
    for j, i in enumerate(np.where(te)[0]):
        g = games[i]
        pred[str(g["gameid"])] = (float(p_full[j]), int(g["blue_win"]))
    print(f"  leakage-free predictions for {len(pred)} 2026 games\n")

    # ---------- 2. match whale bets to games ----------
    data = json.load(open("data/whale-track.json", encoding="utf-8"))
    lol = [x for x in data if wa.is_lol(x)]
    buys = [x for x in lol if (x.get("side") or "").upper() == "BUY"]
    by_date = wa.load_games()
    matched = []
    for b in buys:
        g = wa.match_bet(b, by_date)
        if g is None:
            continue
        b["_game"] = g
        b["_win"] = wa.team_eq(b.get("outcome"), g["winner"])
        b["_outcome_is_blue"] = wa.team_eq(b.get("outcome"), g["blue"])
        matched.append(b)

    # per unique game: median blue-side current price, which whales bet it
    ginfo = {}
    for b in matched:
        gid = str(b["_game"]["gameid"])
        cp = b.get("current_price")
        if cp is None:
            continue
        pblue = cp if b["_outcome_is_blue"] else 1 - cp
        d = ginfo.setdefault(gid, {"g": b["_game"], "cur": [], "whales": set()})
        d["cur"].append(pblue)
        d["whales"].add(b.get("whale"))

    covered = [gid for gid in ginfo if gid in pred]
    print(f"whale games matched: {len(ginfo)} | with a leakage-free prediction: "
          f"{len(covered)}\n")

    # ---------- 3. model performance (leakage-free) per game subset ----------
    def model_on(gids, label):
        acc_n = acc_c = 0
        picks = []
        for gid in gids:
            if gid not in pred:
                continue
            p_blue, blue_win = pred[gid]
            price_blue = st.median(ginfo[gid]["cur"])
            acc_n += 1
            acc_c += int((p_blue > 0.5) == bool(blue_win))
            edge = p_blue - price_blue
            if abs(edge) < EDGE:
                continue
            if edge > 0:
                picks.append((bool(blue_win), price_blue))
            else:
                picks.append((not bool(blue_win), 1 - price_blue))
        acc = acc_c / acc_n if acc_n else 0
        s = bettor_stats(picks)
        print(f"  MODEL on {label} ({acc_n} games)")
        print(f"     straight-up accuracy: {100*acc:.1f}%")
        if s:
            print(f"     as flat-1u bettor (edge>{EDGE:.0%} vs current price): "
                  f"{s['n']} bets, win {100*s['win']:.1f}%, "
                  f"{s['pnl_u']:+.1f}u, ROI {100*s['roi']:+.1f}%")
        else:
            print("     never found an edge over the market")
        return set(gids)

    # ---------- 4. whale performance on the same covered games ----------
    def whale_on(whale, gids, label):
        picks_wp, picks_cp = [], []
        wins = n = 0
        for b in matched:
            gid = str(b["_game"]["gameid"])
            if b.get("whale") != whale or gid not in gids or gid not in pred:
                continue
            n += 1
            wins += int(b["_win"])
            wp, cp = b.get("whale_price"), b.get("current_price")
            if wp:
                picks_wp.append((b["_win"], wp))
            if cp:
                picks_cp.append((b["_win"], cp))
        if not n:
            return
        swp, scp = bettor_stats(picks_wp), bettor_stats(picks_cp)
        print(f"  {whale} on {label} ({n} bets)")
        print(f"     bet win rate: {100*wins/n:.1f}%")
        if swp:
            print(f"     flat-1u @ whale price:   {swp['pnl_u']:+.1f}u  ROI {100*swp['roi']:+.1f}%")
        if scp:
            print(f"     flat-1u @ current price: {scp['pnl_u']:+.1f}u  ROI {100*scp['roi']:+.1f}%")

    sun = {gid for gid in covered if "Sunshine" in ginfo[gid]["whales"]}
    karl = {gid for gid in covered if "karlanthonytowns" in ginfo[gid]["whales"]}

    for gids, label in ((covered, "ALL whale games"),
                        (sun, "games Sunshine bet"),
                        (karl, "games karl bet")):
        print("=" * 66)
        model_on(gids, label)
        print()
        if label == "games Sunshine bet":
            whale_on("Sunshine", gids, label)
        elif label == "games karl bet":
            whale_on("karlanthonytowns", gids, label)
        else:
            whale_on("Sunshine", gids, label)
            whale_on("karlanthonytowns", gids, label)
        print()


if __name__ == "__main__":
    main()
