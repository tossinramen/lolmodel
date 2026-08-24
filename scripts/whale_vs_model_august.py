"""Model vs the whales on LoL games, August 2026 onward. Flat $100 a bet.

Leakage-free: the model is trained on games before 2026-08-01 only, then
predicts the August games the whales bet. Three model bettors are scored -
draft-only bar, draft+team bar, and "both bars agree" - alongside the whales
themselves on the same games.

Entry price is `current_price` (the price on the book when the whale trade was
detected, i.e. what a tailer could actually have got).

Run:  python scripts/whale_vs_model_august.py
"""
import json
import sys
import statistics as st
from collections import defaultdict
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
STAKE = 100.0          # dollars per bet; 1u = $100


def pnl(win, price, stake=STAKE):
    """Binary market: buy at `price`. Win -> stake*(1-p)/p, lose -> -stake."""
    return stake * (1 - price) / price if win else -stake


def report(label, picks):
    """picks: list of (win: bool, entry_price: float)."""
    picks = [(w, p) for w, p in picks if p is not None and 0 < p < 1]
    n = len(picks)
    if not n:
        print(f"  {label:<34} (no bets)")
        return
    money = sum(pnl(w, p) for w, p in picks)
    wins = sum(1 for w, _ in picks if w)
    staked = n * STAKE
    print(f"  {label:<34} {n:>4} bets  {100*wins/n:>5.1f}% win  "
          f"{money/STAKE:>+7.2f}u  ${money:>+9.2f}  ROI {100*money/staked:>+6.1f}%")


def main():
    # ---------- model, trained on pre-August only ----------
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
    print(f"  leakage-free predictions for {len(pred)} August+ games\n")

    # ---------- whale bets -> games ----------
    data = json.load(open(WHALE_JSON, encoding="utf-8"))
    lol = [x for x in data if wa.is_lol(x)]
    buys = [x for x in lol if (x.get("side") or "").upper() == "BUY"]
    by_date = wa.load_games()

    matched = []
    for b in buys:
        g = wa.match_bet(b, by_date)
        if g is None or pd.Timestamp(g["date"]) < CUT:
            continue
        b["_game"] = g
        b["_win"] = wa.team_eq(b.get("outcome"), g["winner"])
        b["_blue"] = wa.team_eq(b.get("outcome"), g["blue"])
        matched.append(b)

    # game start times, to tell pre-game bets from in-game (live) bets
    gstart = {}
    for _, r in pd.read_csv(CSV_DATES, usecols=["gameid", "date"],
                            low_memory=False).iterrows():
        gstart[str(r["gameid"])] = pd.Timestamp(r["date"])

    ginfo = {}
    for b in matched:
        gid = str(b["_game"]["gameid"])
        cp = b.get("current_price")
        if cp is None:
            continue
        ts = b.get("trade_timestamp")
        b["_pregame"] = False
        if ts and gid in gstart:
            t = pd.Timestamp(datetime.fromtimestamp(int(ts), tz=timezone.utc)
                             ).tz_localize(None)
            b["_pregame"] = t < gstart[gid]
        pblue = cp if b["_blue"] else 1 - cp
        d = ginfo.setdefault(gid, {"g": b["_game"], "cur": [], "whales": set(),
                                   "pre": []})
        d["cur"].append(pblue)
        d["whales"].add(b.get("whale"))
        if b["_pregame"]:
            d["pre"].append(pblue)

    covered = sorted(gid for gid in ginfo if gid in pred)
    print(f"LoL BUY bets in whale-track.json: {len(buys)}")
    print(f"  matched to an August+ game: {len(matched)} bets "
          f"over {len(ginfo)} unique games")
    print(f"  of those, with a leakage-free prediction: {len(covered)} games")
    if not covered:
        print("\nNothing to score.")
        return
    ds = [ginfo[g]["g"]["date"] for g in covered]
    print(f"  date range: {min(ds)} -> {max(ds)}")
    lgs = defaultdict(int)
    for gid in covered:
        lgs[str(ginfo[gid]["g"].get("league"))] += 1
    print("  leagues: " + ", ".join(f"{k} {v}" for k, v in
                                    sorted(lgs.items(), key=lambda x: -x[1])))

    # ---------- model as bettor ----------
    picks_d, picks_f, picks_both = [], [], []
    agree_n = 0
    for gid in covered:
        p_f, p_d, blue_win = pred[gid]
        price_blue = st.median(ginfo[gid]["cur"])
        if not (0 < price_blue < 1):
            continue
        for p, bucket in ((p_d, picks_d), (p_f, picks_f)):
            if p > 0.5:
                bucket.append((bool(blue_win), price_blue))
            else:
                bucket.append((not bool(blue_win), 1 - price_blue))
        if (p_d > 0.5) == (p_f > 0.5):
            agree_n += 1
            if p_f > 0.5:
                picks_both.append((bool(blue_win), price_blue))
            else:
                picks_both.append((not bool(blue_win), 1 - price_blue))

    print(f"\n{'='*94}")
    print(f"FOLLOWING THE MODEL - flat $100 on its pick, every game "
          f"(1u = $100)")
    print(f"{'='*94}")
    report("draft bar only", picks_d)
    report("draft + team bar", picks_f)
    report(f"both bars agree ({agree_n}/{len(covered)} games)", picks_both)

    # ---------- pre-game prices only ----------
    pre_gids = [g for g in covered if ginfo[g]["pre"]]
    pd_, pf_, pb_ = [], [], []
    for gid in pre_gids:
        p_f, p_d, blue_win = pred[gid]
        price_blue = st.median(ginfo[gid]["pre"])
        if not (0 < price_blue < 1):
            continue
        for p, bucket in ((p_d, pd_), (p_f, pf_)):
            if p > 0.5:
                bucket.append((bool(blue_win), price_blue))
            else:
                bucket.append((not bool(blue_win), 1 - price_blue))
        if (p_d > 0.5) == (p_f > 0.5):
            if p_f > 0.5:
                pb_.append((bool(blue_win), price_blue))
            else:
                pb_.append((not bool(blue_win), 1 - price_blue))

    print(f"\n{'='*94}")
    print(f"PRE-GAME PRICES ONLY - the {len(pre_gids)} games where a whale bet "
          f"before kickoff")
    print(f"{'='*94}")
    report("draft bar only", pd_)
    report("draft + team bar", pf_)
    report("both bars agree", pb_)

    # ---------- edge-filtered variant ----------
    print(f"\n{'='*94}")
    print("SAME, BUT ONLY WHEN THE MODEL BEATS THE MARKET PRICE")
    print(f"{'='*94}")
    for edge in (0.03, 0.05, 0.10):
        print(f"  -- edge > {edge:.0%} --")
        ed, ef, eb = [], [], []
        for gid in covered:
            p_f, p_d, blue_win = pred[gid]
            price_blue = st.median(ginfo[gid]["cur"])
            if not (0 < price_blue < 1):
                continue
            for p, bucket in ((p_d, ed), (p_f, ef)):
                e = p - price_blue
                if abs(e) < edge:
                    continue
                if e > 0:
                    bucket.append((bool(blue_win), price_blue))
                else:
                    bucket.append((not bool(blue_win), 1 - price_blue))
            e = p_f - price_blue
            if abs(e) >= edge and (p_d > 0.5) == (p_f > 0.5):
                if e > 0:
                    eb.append((bool(blue_win), price_blue))
                else:
                    eb.append((not bool(blue_win), 1 - price_blue))
        report("draft bar only", ed)
        report("draft + team bar", ef)
        report("both bars agree", eb)

    # ---------- the whales on the same games ----------
    print(f"\n{'='*94}")
    print("THE WHALES ON THOSE SAME GAMES - flat $100 per bet")
    print(f"{'='*94}")
    per = defaultdict(list)
    for b in matched:
        gid = str(b["_game"]["gameid"])
        if gid not in pred:
            continue
        per[b.get("whale")].append((b["_win"], b.get("current_price")))
        per["ALL WHALES"].append((b["_win"], b.get("current_price")))
    for whale, picks in sorted(per.items(), key=lambda x: -len(x[1])):
        report(whale, picks)

    print("\n  (whales at the price they actually paid:)")
    perw = defaultdict(list)
    for b in matched:
        if str(b["_game"]["gameid"]) in pred:
            perw[b.get("whale")].append((b["_win"], b.get("whale_price")))
    for whale, picks in sorted(perw.items(), key=lambda x: -len(x[1])):
        report(whale + " @ own price", picks)


if __name__ == "__main__":
    main()
