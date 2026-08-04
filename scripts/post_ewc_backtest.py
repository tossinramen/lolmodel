"""Blind post-EWC backtest.

Trains the model on every game up to and including the last EWC match
(2026-07-19), then predicts every game after that date. The model has never
seen any post-EWC result, so this is a true forward test - not a holdout that
shares a season with the training data.

Reports:
  1. draft-only vs draft+team accuracy on all post-EWC games
  2. head-to-head vs Sunshine / karlanthonytowns on the games they bet after
     EWC, staking the SAME dollar amount the whale staked on each bet

Run:  python scripts/post_ewc_backtest.py
"""
import json
import sys
import statistics as st
from collections import defaultdict

import numpy as np
import pandas as pd

sys.path.insert(0, "model")
sys.path.insert(0, "scripts")
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from train_model import (load_matches, load_counters, build_features,
                         fit_models, predict_ens, FEATURES, N_DRAFT)
import whale_analysis as wa

CSV = "data/lol_data_2026_cleaned.csv"


def ewc_cutoff():
    d = pd.read_csv(CSV, usecols=["league", "date"], low_memory=False)
    lg = d["league"].astype(str).str.strip().str.upper()
    return pd.Timestamp(d.loc[lg == "EWC", "date"].max())


def profit(win, price, stake):
    """Binary market: stake `stake` at `price`; win pays stake*(1-p)/p."""
    if price is None or not (0 < price < 1):
        return None
    return stake * (1 - price) / price if win else -stake


def main():
    cut = ewc_cutoff()
    print(f"EWC ends: {cut}  -> train on games <= this, predict everything after\n")

    games = load_matches()
    counters, _ = load_counters()
    X, y, _ = build_features(games, counters, region_aware=True)
    dates = np.array([g["date"] for g in games])
    yrs = np.array([g["year"] for g in games])

    tr = dates <= cut
    te = dates > cut
    print(f"train: {tr.sum()} games (through EWC)   test: {te.sum()} games (after EWC)")

    draft_cols = list(range(N_DRAFT))
    sc, lr, gb = fit_models(X[tr], y[tr], yrs[tr])
    _, _, p_full = predict_ens(sc, lr, gb, X[te])
    scd, lrd, gbd = fit_models(X[tr], y[tr], yrs[tr], cols=draft_cols)
    _, _, p_draft = predict_ens(scd, lrd, gbd, X[te], cols=draft_cols)

    yte = y[te]
    acc_full = ((p_full > 0.5) == yte).mean()
    acc_draft = ((p_draft > 0.5) == yte).mean()
    from sklearn.metrics import roc_auc_score, log_loss
    print("\n" + "=" * 68)
    print(f"BLIND ACCURACY ON {te.sum()} POST-EWC GAMES (model never saw them)")
    print("-" * 68)
    print(f"  {'features':<14}{'accuracy':>10}{'AUC':>9}{'logloss':>10}")
    for name, p in (("draft only", p_draft), ("draft+team", p_full)):
        print(f"  {name:<14}{((p>0.5)==yte).mean():>9.1%}"
              f"{roc_auc_score(yte, p):>9.3f}{log_loss(yte, p):>10.3f}")
    print(f"  -> team info adds {100*(acc_full-acc_draft):+.1f} accuracy points")

    # gameid -> (P(blue), blue_win)
    pred = {}
    for j, i in enumerate(np.where(te)[0]):
        g = games[i]
        pred[str(g["gameid"])] = (float(p_full[j]), int(g["blue_win"]),
                                  float(p_draft[j]))

    # ---------- whale head-to-head ----------
    data = json.load(open("data/whale-track.json", encoding="utf-8"))
    buys = [x for x in data if wa.is_lol(x) and (x.get("side") or "").upper() == "BUY"]
    by_date = wa.load_games()

    per_whale = defaultdict(list)
    for b in buys:
        g = wa.match_bet(b, by_date)
        if g is None:
            continue
        gid = str(g["gameid"])
        if gid not in pred:          # only post-EWC games
            continue
        stake = b.get("usd_value") or 0
        if stake <= 0:
            continue
        b["_gid"] = gid
        b["_win"] = wa.team_eq(b.get("outcome"), g["winner"])
        b["_is_blue"] = wa.team_eq(b.get("outcome"), g["blue"])
        per_whale[b.get("whale")].append(b)

    print("\n" + "=" * 68)
    print("HEAD-TO-HEAD ON POST-EWC GAMES THEY BET")
    print("(model stakes the SAME dollar amount as the whale on each bet;")
    print(" model buys its own pick - price = whale's price on the same side,")
    print(" or 1-price on the opposite side)")

    for whale in ("Sunshine", "karlanthonytowns"):
        bets = per_whale.get(whale) or []
        if not bets:
            continue
        stakes = [b["usd_value"] for b in bets]
        unit = st.median(stakes)

        w_wins = sum(1 for b in bets if b["_win"])
        w_pnl_wp = w_pnl_cp = 0.0
        m_wins = 0
        m_pnl_wp = m_pnl_cp = 0.0
        agree = 0
        staked = 0.0

        for b in bets:
            stake = b["usd_value"]
            staked += stake
            wp, cp = b.get("whale_price"), b.get("current_price")
            # whale side
            pw = profit(b["_win"], wp, stake)
            if pw is not None:
                w_pnl_wp += pw
            pc = profit(b["_win"], cp, stake)
            if pc is not None:
                w_pnl_cp += pc

            # model side on the same game
            p_blue, blue_win, _ = pred[b["_gid"]]
            model_blue = p_blue > 0.5
            model_win = (blue_win == 1) if model_blue else (blue_win == 0)
            same_side = (model_blue == b["_is_blue"])
            agree += int(same_side)
            m_wins += int(model_win)
            mwp = wp if same_side else (1 - wp if wp else None)
            mcp = cp if same_side else (1 - cp if cp else None)
            pm = profit(model_win, mwp, stake)
            if pm is not None:
                m_pnl_wp += pm
            pmc = profit(model_win, mcp, stake)
            if pmc is not None:
                m_pnl_cp += pmc

        n = len(bets)
        print("\n" + "-" * 68)
        print(f"{whale}: {n} post-EWC bets  |  1u = ${unit:,.0f} (their median bet)"
              f"  |  total staked ${staked:,.0f}")
        print(f"  model agreed with them on {agree}/{n} bets ({100*agree/n:.0f}%)")
        print(f"  {'':<22}{'win rate':>10}{'profit $':>14}{'units':>10}{'ROI':>9}")
        print(f"  {whale[:20]:<22}{100*w_wins/n:>9.1f}%{w_pnl_wp:>14,.0f}"
              f"{w_pnl_wp/unit:>+10.1f}{100*w_pnl_wp/staked:>+8.1f}%")
        print(f"  {'YOUR MODEL':<22}{100*m_wins/n:>9.1f}%{m_pnl_wp:>14,.0f}"
              f"{m_pnl_wp/unit:>+10.1f}{100*m_pnl_wp/staked:>+8.1f}%")
        print(f"  --- same bets, entering at CURRENT price instead ---")
        print(f"  {whale[:20]:<22}{'':>10}{w_pnl_cp:>14,.0f}"
              f"{w_pnl_cp/unit:>+10.1f}{100*w_pnl_cp/staked:>+8.1f}%")
        print(f"  {'YOUR MODEL':<22}{'':>10}{m_pnl_cp:>14,.0f}"
              f"{m_pnl_cp/unit:>+10.1f}{100*m_pnl_cp/staked:>+8.1f}%")

        # Flat 1u on every bet: removes the whale's sizing so this compares
        # picking skill alone (matched sizing lets a few oversized bets decide
        # the result).
        fw = fm = 0.0
        for b in bets:
            wp = b.get("whale_price")
            if not wp:
                continue
            p_blue, blue_win, _ = pred[b["_gid"]]
            model_blue = p_blue > 0.5
            model_win = (blue_win == 1) if model_blue else (blue_win == 0)
            same_side = (model_blue == b["_is_blue"])
            pv = profit(b["_win"], wp, 1.0)
            if pv is not None:
                fw += pv
            mv = profit(model_win, wp if same_side else 1 - wp, 1.0)
            if mv is not None:
                fm += mv
        print(f"  --- FLAT 1u every bet (isolates picking skill from sizing) ---")
        print(f"  {whale[:20]:<22}{'':>10}{'':>14}{fw:>+10.1f}{100*fw/n:>+8.1f}%")
        print(f"  {'YOUR MODEL':<22}{'':>10}{'':>14}{fm:>+10.1f}{100*fm/n:>+8.1f}%")


if __name__ == "__main__":
    main()
