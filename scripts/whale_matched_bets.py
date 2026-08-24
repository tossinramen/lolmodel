"""Apples-to-apples: the model shadows each whale bet one-for-one.

The earlier script bet the model ONCE per unique game while the whales bet the
same game many times (scaling in at different prices), so the bet counts were
not comparable. Here, for every whale bet, the model places its own $100 bet on
the SAME game at the SAME moment's price - only the side can differ.

Run:  python scripts/whale_matched_bets.py
"""
import json
import sys
from collections import defaultdict, Counter
from datetime import datetime, timezone

import numpy as np
import pandas as pd

sys.path.insert(0, "model")
sys.path.insert(0, "scripts")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from train_model import (load_matches, load_counters, build_features,
                         fit_models, predict_ens, N_DRAFT)
import whale_analysis as wa

WHALE_JSON = "whale-track.json"
CSV_DATES = "data/lol_data_2026_cleaned.csv"
CUT = pd.Timestamp("2026-08-01")
STAKE = 100.0


def pnl(win, price):
    return STAKE * (1 - price) / price if win else -STAKE


def report(label, picks):
    """picks: list of (win, entry_price)."""
    picks = [(w, p) for w, p in picks if p is not None and 0 < p < 1]
    n = len(picks)
    if not n:
        print(f"  {label:<36} (no bets)")
        return
    money = sum(pnl(w, p) for w, p in picks)
    wins = sum(1 for w, _ in picks if w)
    avg = sum(p for _, p in picks) / n
    print(f"  {label:<36} {n:>4} bets  {100*wins/n:>5.1f}% win  "
          f"avg px {avg:.2f}  {money/STAKE:>+7.2f}u  ${money:>+9.2f}  "
          f"ROI {100*money/(n*STAKE):>+6.1f}%")


def main():
    print("Training on games before 2026-08-01 ...")
    games = load_matches()
    counters, _ = load_counters()
    X, y, _ = build_features(games, counters, region_aware=True)
    dates = np.array([g["date"] for g in games])
    yrs = np.array([g["year"] for g in games])
    tr, te = dates < CUT, dates >= CUT

    cols = list(range(N_DRAFT))
    sc, lr, gb = fit_models(X[tr], y[tr], yrs[tr])
    _, _, p_full = predict_ens(sc, lr, gb, X[te])
    scd, lrd, gbd = fit_models(X[tr], y[tr], yrs[tr], cols=cols)
    _, _, p_draft = predict_ens(scd, lrd, gbd, X[te], cols=cols)

    pred = {}
    for j, i in enumerate(np.where(te)[0]):
        pred[str(games[i]["gameid"])] = (float(p_full[j]), float(p_draft[j]),
                                         int(games[i]["blue_win"]))

    gstart = {}
    df = pd.read_csv(CSV_DATES, usecols=["gameid", "date"], low_memory=False)
    for gid, d in zip(df["gameid"], df["date"]):
        gstart[str(gid)] = pd.Timestamp(d)

    data = json.load(open(WHALE_JSON, encoding="utf-8"))
    lol = [x for x in data if wa.is_lol(x)]
    buys = [x for x in lol if (x.get("side") or "").upper() == "BUY"]
    by_date = wa.load_games()

    bets = []
    for b in buys:
        g = wa.match_bet(b, by_date)
        if g is None or pd.Timestamp(g["date"]) < CUT:
            continue
        gid = str(g["gameid"])
        cp = b.get("current_price")
        if gid not in pred or cp is None or not (0 < cp < 1):
            continue
        bought_blue = bool(wa.team_eq(b.get("outcome"), g["blue"]))
        ts = b.get("trade_timestamp")
        pre = False
        if ts and gid in gstart:
            t = pd.Timestamp(datetime.fromtimestamp(int(ts), tz=timezone.utc)
                             ).tz_localize(None)
            pre = t < gstart[gid]
        bets.append({
            "whale": b.get("whale"),
            "gid": gid,
            "bought_blue": bought_blue,
            "price_blue": cp if bought_blue else 1 - cp,
            "entry": cp,                    # price of the side HE bought
            "whale_price": b.get("whale_price"),
            "win": bool(wa.team_eq(b.get("outcome"), g["winner"])),
            "pre": pre,
        })

    per_whale = defaultdict(list)
    for b in bets:
        per_whale[b["whale"]].append(b)

    print(f"\n{'='*104}")
    print("WHY THE BET COUNTS DIFFERED")
    print(f"{'='*104}")
    for w, bs in sorted(per_whale.items(), key=lambda x: -len(x[1])):
        gids = Counter(b["gid"] for b in bs)
        mx = gids.most_common(1)[0][1]
        print(f"  {w:<22} {len(bs):>4} bets over {len(gids):>3} unique games "
              f"= {len(bs)/len(gids):.1f} bets/game  (up to {mx} on one game)")
    allg = len({b["gid"] for b in bets})
    print(f"\n  The model fires ONCE per game ({allg} games total). The whales")
    print("  scale into the same game repeatedly, so raw bet counts never "
          "matched.")

    def shadow(bs, which):
        picks = []
        for b in bs:
            p_f, p_d, blue_win = pred[b["gid"]]
            p = p_f if which == "full" else p_d
            if p > 0.5:
                picks.append((bool(blue_win), b["price_blue"]))
            else:
                picks.append((not bool(blue_win), 1 - b["price_blue"]))
        return picks

    def shadow_agree(bs):
        picks = []
        for b in bs:
            p_f, p_d, blue_win = pred[b["gid"]]
            if (p_f > 0.5) != (p_d > 0.5):
                continue
            if p_f > 0.5:
                picks.append((bool(blue_win), b["price_blue"]))
            else:
                picks.append((not bool(blue_win), 1 - b["price_blue"]))
        return picks

    for whale in ("Sunshine", "karlanthonytowns", "__ALL__"):
        bs = (bets if whale == "__ALL__" else per_whale.get(whale, []))
        if not bs:
            continue
        name = "ALL WHALES" if whale == "__ALL__" else whale
        for label, subset in (("all bets", bs),
                              ("pre-game bets only",
                               [b for b in bs if b["pre"]])):
            if not subset:
                continue
            print(f"\n{'='*104}")
            print(f"BET-FOR-BET vs {name} - {label}: "
                  f"{len(subset)} bets, same games, same prices, $100 each")
            print(f"{'='*104}")
            report(f"{name} (his own side)",
                   [(b["win"], b["entry"]) for b in subset])
            report("model: draft + team bar", shadow(subset, "full"))
            report("model: draft bar only", shadow(subset, "draft"))
            report("model: both bars agree", shadow_agree(subset))
            same = sum(1 for b in subset
                       if (pred[b["gid"]][0] > 0.5) == b["bought_blue"])
            print(f"\n  model (draft+team) took the SAME side on "
                  f"{same}/{len(subset)} bets ({100*same/len(subset):.0f}%)")


if __name__ == "__main__":
    main()
