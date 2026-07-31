"""Analyze the whale-track.json Polymarket bets against actual LoL results.

Steps:
  1. filter to League of Legends bets -> data/whale-track-lol.json
  2. match each bet to its game in data/lol_data_2026_cleaned.csv
  3. per whale: win rate, profit at whale price vs current price (in $ and units),
     unit-size inference, and detection lag.

Run:  python scripts/whale_analysis.py
"""
import json
import re
import sys
import statistics as st
from collections import defaultdict, Counter
from datetime import datetime, timezone

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

WHALE = "data/whale-track.json"
LOL_OUT = "data/whale-track-lol.json"
CSV = "data/lol_data_2026_cleaned.csv"


def is_lol(rec):
    m = (rec.get("market") or "").lower()
    return "league of legends" in m or m.startswith("lol")


def norm(name):
    return re.sub(r"[^a-z0-9]", "", (name or "").lower())


def team_eq(a, b):
    na, nb = norm(a), norm(b)
    if not na or not nb:
        return False
    return na == nb or (len(na) >= 3 and len(nb) >= 3 and (na in nb or nb in na))


def parse_market(market):
    """'LoL: A vs B - Game 3 Winner' -> (A, B, game_num|None)."""
    body = re.sub(r"(?i)^lol:\s*", "", market or "").strip()
    gnum = None
    mg = re.search(r"(?i)game\s+(\d+)", body)
    if mg:
        gnum = int(mg.group(1))
    body = re.split(r"\s+-\s+", body)[0]  # drop "- Game N Winner"
    parts = re.split(r"(?i)\s+vs\.?\s+", body)
    if len(parts) != 2:
        return None, None, gnum
    return parts[0].strip(), parts[1].strip(), gnum


def slug_date(slug):
    m = re.search(r"(20\d\d-\d\d-\d\d)", slug or "")
    return m.group(1) if m else None


def load_games():
    df = pd.read_csv(CSV, low_memory=False)
    games = []
    for _, r in df.iterrows():
        blue_t, red_t = r["player1_teamname"], r["player6_teamname"]
        try:
            blue_win = int(r["player1_result"]) == 1
        except (ValueError, TypeError):
            continue
        d = str(r["date"])[:10]
        try:
            gnum = int(r["game"])
        except (ValueError, TypeError):
            gnum = None
        games.append({
            "gameid": r["gameid"], "date": d, "gnum": gnum,
            "blue": blue_t, "red": red_t, "blue_win": blue_win,
            "winner": blue_t if blue_win else red_t,
            "league": r.get("league"),
        })
    by_date = defaultdict(list)
    for g in games:
        by_date[g["date"]].append(g)
    return by_date


def date_neighbors(dstr):
    d = datetime.strptime(dstr, "%Y-%m-%d")
    from datetime import timedelta
    return [(d + timedelta(days=k)).strftime("%Y-%m-%d") for k in (0, -1, 1)]


def match_bet(bet, by_date):
    a, b, gnum = parse_market(bet.get("market"))
    if not a or not b:
        return None
    bd = slug_date(bet.get("slug"))
    if not bd:
        return None
    cands = []
    for dd in date_neighbors(bd):
        for g in by_date.get(dd, []):
            teams_ok = ((team_eq(a, g["blue"]) and team_eq(b, g["red"])) or
                        (team_eq(a, g["red"]) and team_eq(b, g["blue"])))
            if not teams_ok:
                continue
            if gnum is not None and g["gnum"] is not None and g["gnum"] != gnum:
                continue
            cands.append((dd == bd, g))
    if not cands:
        return None
    # prefer same-day match
    cands.sort(key=lambda x: (not x[0]))
    return cands[0][1]


def profit_at(win, price, stake):
    """Binary market: buy `outcome` at `price`, staking `stake` dollars.
    Return $ profit. Win -> stake*(1-price)/price ; lose -> -stake."""
    if price is None or price <= 0 or price >= 1:
        return None
    return stake * (1 - price) / price if win else -stake


def infer_unit(stakes):
    """Estimate 1 unit: the median stake, and note round-number clustering."""
    stakes = sorted(stakes)
    med = st.median(stakes)
    # round each to nearest 50 and see the most common bucket near the bottom
    buckets = Counter(round(s / 50) * 50 for s in stakes)
    common = buckets.most_common(5)
    return med, common


def model_compare(matched):
    """The model as a 3rd 'bettor': on the unique games the whales bet, use the
    model's PRE-MATCH team-only win prob (what a tailing bot would have) and bet
    a flat 1u on any side where the model's prob beats the current market price.
    """
    try:
        sys.path.insert(0, "model")
        import serve
    except Exception as e:
        print(f"[model comparison skipped: could not import serve.py: {e}]")
        return

    SHRINK_EMPTY = 0.35   # serve.py shrinks empty-draft output toward 0.5 by this

    # unique games with a market price for the blue side
    games = {}
    for b in matched:
        g = b["_game"]
        cp = b.get("current_price")
        if cp is None:
            continue
        pblue = cp if b["_outcome_is_blue"] else 1 - cp
        games.setdefault(g["gameid"], {"g": g, "pblue": []})["pblue"].append(pblue)

    n_correct = n_games = 0
    bet_u = wins = staked_u = 0
    pnl_u = 0.0
    EDGE = 0.03
    for gid, rec in games.items():
        g = rec["g"]
        price_blue = st.median(rec["pblue"])
        try:
            out = serve.predict(serve.DraftIn(blue=[], red=[],
                                              blueTeam=g["blue"], redTeam=g["red"]))
        except Exception:
            continue
        p_shrunk = out.get("withTeam")
        if p_shrunk is None:
            continue
        p_blue = 0.5 + (p_shrunk - 0.5) / SHRINK_EMPTY      # unshrink to raw signal
        p_blue = min(0.99, max(0.01, p_blue))
        n_games += 1
        if (p_blue > 0.5) == g["blue_win"]:
            n_correct += 1
        # bet the side the model likes if it beats the market price
        edge_blue = p_blue - price_blue
        if abs(edge_blue) < EDGE:
            continue
        if edge_blue > 0:               # back blue
            price, win = price_blue, g["blue_win"]
        else:                            # back red
            price, win = 1 - price_blue, not g["blue_win"]
        if price <= 0 or price >= 1:
            continue
        bet_u += 1
        staked_u += 1
        wins += int(win)
        pnl_u += (1 - price) / price if win else -1.0

    print("=" * 66)
    print(f"YOUR MODEL as a 3rd bettor  (pre-match, team-only signal)")
    print(f"  straight-up accuracy on the {n_games} games they bet: "
          f"{100*n_correct/n_games:.1f}%" if n_games else "  no games")
    print(f"  as a bettor (flat 1u, only when model edge > {EDGE:.0%} vs current price):")
    if bet_u:
        print(f"     bet {bet_u} games | win rate {100*wins/bet_u:.1f}% | "
              f"profit {pnl_u:+.1f}u | ROI {100*pnl_u/staked_u:+.1f}%")
    else:
        print("     model never found an edge over the market price.")
    print()


def main():
    data = json.load(open(WHALE, encoding="utf-8"))
    lol = [x for x in data if is_lol(x)]
    json.dump(lol, open(LOL_OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=0)
    print(f"Wrote {LOL_OUT}: {len(lol)} LoL bets (of {len(data)} total)\n")

    by_date = load_games()

    buys = [x for x in lol if (x.get("side") or "").upper() == "BUY"]
    print(f"BUY bets: {len(buys)}  (SELL/other excluded: {len(lol) - len(buys)})")

    # ---- match ----
    matched, unmatched = [], []
    for bet in buys:
        g = match_bet(bet, by_date)
        if g is None:
            unmatched.append(bet)
            continue
        outcome = bet.get("outcome")
        win = team_eq(outcome, g["winner"])
        bet["_win"] = win
        bet["_league"] = g["league"]
        bet["_game"] = g
        bet["_outcome_is_blue"] = team_eq(outcome, g["blue"])
        matched.append(bet)
    print(f"matched to a result: {len(matched)}/{len(buys)} "
          f"({100*len(matched)/len(buys):.0f}%)   unmatched: {len(unmatched)}\n")
    if unmatched:
        print("  sample unmatched:")
        for u in unmatched[:6]:
            print("   ", u.get("market"), "|", u.get("slug"))
        print()

    # ---- per-whale metrics ----
    for whale in ("Sunshine", "karlanthonytowns", "thanatos"):
        ms = [b for b in matched if b.get("whale") == whale]
        if not ms:
            continue
        wins = sum(1 for b in ms if b["_win"])
        stakes = [b.get("usd_value") or 0 for b in ms]
        med_u, buckets = infer_unit([s for s in stakes if s > 0])

        pnl_wp = pnl_cp = staked = 0.0
        cp_ok = 0
        for b in ms:
            stake = b.get("usd_value") or 0
            staked += stake
            p_wp = profit_at(b["_win"], b.get("whale_price"), stake)
            if p_wp is not None:
                pnl_wp += p_wp
            cp = b.get("current_price")
            p_cp = profit_at(b["_win"], cp, stake)
            if p_cp is not None:
                pnl_cp += p_cp
                cp_ok += 1

        print("=" * 66)
        print(f"{whale}   ({len(ms)} matched bets)")
        print(f"  win rate:        {wins}/{len(ms)} = {100*wins/len(ms):.1f}%")
        print(f"  avg whale price: {st.mean([b['whale_price'] for b in ms if b.get('whale_price')]):.3f}")
        print(f"  total staked:    ${staked:,.0f}")
        print(f"  1 unit (est):    ${med_u:,.0f}  (= median bet)")
        print(f"     avg bet:      ${st.mean(stakes):,.0f} = {st.mean(stakes)/med_u:.1f}u"
              f"   |  common ~sizes: {[(f'${b}',n) for b,n in buckets]}")
        print(f"  --- profit at WHALE price ---")
        print(f"     ${pnl_wp:,.0f}   =  {pnl_wp/med_u:+.1f}u   |  ROI {100*pnl_wp/staked:+.1f}%")
        print(f"  --- profit at CURRENT price (tailed; {cp_ok}/{len(ms)} have a price) ---")
        print(f"     ${pnl_cp:,.0f}   =  {pnl_cp/med_u:+.1f}u   |  ROI {100*pnl_cp/staked:+.1f}%")
        print()

    # ---- model as 3rd bettor ----
    model_compare(matched)

    # ---- lag ----
    print("=" * 66)
    print("DETECTION LAG (placement -> your signal)")
    trade_to_rpc, trade_to_rest, rpc_to_rest = [], [], []
    for b in lol:
        ts = b.get("trade_timestamp")
        rpc = b.get("rpc_detected_at")
        rest = b.get("rest_confirmed_at")
        try:
            t0 = datetime.fromtimestamp(int(ts), tz=timezone.utc) if ts else None
        except (ValueError, TypeError):
            t0 = None
        def parse(x):
            try:
                return datetime.fromisoformat(x)
            except (ValueError, TypeError):
                return None
        trpc, trest = parse(rpc), parse(rest)
        if t0 and trpc:
            trade_to_rpc.append((trpc - t0).total_seconds())
        if t0 and trest:
            trade_to_rest.append((trest - t0).total_seconds())
        if b.get("rpc_to_rest_lag_s") is not None:
            rpc_to_rest.append(b["rpc_to_rest_lag_s"])

    def summ(v, label):
        if not v:
            print(f"  {label}: n/a")
            return
        v = sorted(v)
        print(f"  {label}: median {st.median(v):.1f}s  mean {st.mean(v):.1f}s  "
              f"p90 {v[int(len(v)*0.9)]:.1f}s  (n={len(v)})")
    summ(trade_to_rpc, "on-chain stamp -> RPC detected")
    summ(trade_to_rest, "on-chain stamp -> REST confirmed")
    summ(rpc_to_rest, "RPC -> REST confirm")
    print("\n  Note: the RPC value is NEGATIVE - the tracker catches the whale's")
    print("  transaction in the mempool ~15s BEFORE it is timestamped on-chain.")
    print("  So the RPC signal is effectively real-time: a bot on the RPC feed")
    print("  could act within a few seconds of the whale (at ~the same price).")
    print("  The REST feed is the slow path - it lands ~15s AFTER the on-chain")
    print("  stamp (and ~34s after RPC), so don't tail on REST if speed matters.")


if __name__ == "__main__":
    main()
