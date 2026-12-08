"""Simulate the coming NBA games and write lol-site/public/nba_sims.json.

    python nba/update.py              # board first: slate, rosters, injuries, props
    cd nba && python -m nbasim.run    # 5,000 sims per game (~1 minute)

Each game is played possession by possession 5,000 times with the players
expected to dress (Rotowire injury statuses -> chance he plays), anchored to
the market spread and total. The spread pick comes from the rating model
(nbasim.model): the side of the line its projected margin favours.
"""
import argparse
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime

import numpy as np
import pandas as pd

from nbaprops import config

from . import data, engine as E, model as M
from . import params as PR
from . import parlay as PL
from . import sim
from . import top20

OUT_JSON = config.ROOT.parent / "lol-site" / "public" / "nba_sims.json"
P_STATUS = {"out": 0.0, "out for season": 0.0, "doubtful": 0.15, "questionable": 0.5, "gtd": 0.5,
            "game time decision": 0.5, "day-to-day": 0.6, "probable": 0.9}
SHOW = ["pts", "reb", "ast", "fg3m", "stl", "blk", "tov", "pra"]
BOX = ["min", "pts", "reb", "ast", "stl", "blk", "tov", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta", "oreb", "dreb"]


def norm_name(n):
    """'Jaime Jaquez Jr.' and 'Jaime Jaquez' match: no accents, punctuation or suffixes."""
    import unicodedata
    n = unicodedata.normalize("NFKD", n).encode("ascii", "ignore").decode().lower()
    n = "".join(ch for ch in n if ch.isalnum() or ch == " ")
    parts = [w for w in n.split() if w not in ("jr", "sr", "ii", "iii", "iv", "v")]
    return " ".join(parts)


def p_play_of(status):
    s = (status or "").strip().lower()
    for k, v in P_STATUS.items():
        if s.startswith(k):
            return v
    return 0.5 if s else 1.0


def pct(a, qs=(10, 25, 50, 75, 90)):
    return [round(float(x), 1) for x in np.percentile(a, qs)]


def market_of(L, d, home, away):
    x = L[(L.date == d) & (L.home == home) & (L.away == away)]
    if x.empty or pd.isna(x.home_line.iloc[0]) or pd.isna(x.total.iloc[0]):
        return None
    r = x.iloc[0]
    f = lambda v: None if v is None or v != v else float(v)
    return {"spread": -float(r.home_line), "home_line": float(r.home_line), "total": float(r.total),
            "ml_home": f(r.ml_home), "ml_away": f(r.ml_away), "book": r.book}


def spread_pick(home, away, proj, spread):
    """Side of the market spread the projection favours (spread: + = home favoured by)."""
    if proj is None or spread is None or proj == spread:
        return None
    if proj > spread:
        team, line = home, -spread
    else:
        team, line = away, spread
    return {"team": team, "side": "home" if team == home else "away", "line": float(line),
            "label": f"{team} {'PK' if line == 0 else f'{line:+g}'}", "edge": round(abs(proj - spread), 1)}


def grade_spread(pick, margin, spread):
    if not pick or margin is None or margin != margin:
        return None
    cov = margin - spread
    if cov == 0:
        return "P"
    return "W" if (cov > 0) == (pick["side"] == "home") else "L"


def summarize(g, scores, stats, meta, props, market, names, pos):
    home, away = meta["home"], meta["away"]
    h, a = scores[:, 0].astype(int), scores[:, 1].astype(int)
    n = len(h)
    margin, total = h - a, h + a
    win = {"home": round(float((h > a).mean()), 4), "away": round(float((a > h).mean()), 4), "tie": 0.0}
    pprops = {}
    for pr in props:
        pprops.setdefault(str(pr["pid"]), []).append(pr)
    players, team = [], {}
    for side in g.sides:
        tot = {c: np.zeros(n) for c in ("pts", "reb", "ast", "fg3m", "tov", "stl", "blk", "fga", "fgm")}
        for p in side.players:
            pid = p["pid"]
            pi = g.pidx[pid]
            for c in tot:
                tot[c] += sim.col(stats, pi, c)
            own = sim.own_rows(stats, pi)
            plays = float((stats[:, pi * E.NSTAT + E.ACT] == 1).mean())
            mins = stats[:, pi * E.NSTAT + E.MIN]
            m_play = float(mins[mins > 0].mean()) if (mins > 0).any() else 0.0
            if m_play < 4 and str(pid) not in pprops:
                continue
            line = {}
            for c in SHOW:
                x = sim.col(own, pi, c)
                line[c] = {"m": round(float(x.mean()), 1), "q": pct(x), "proj": float(np.median(x))}
            offers = []
            # a player the sims expect to sit (out / doubtful / outside the rotation) gets no Sim on his
            # lines: too few sims include him, so his numbers fall back to all-zero sims ("0, under 100%")
            for pr in pprops.get(str(pid), []) if plays >= 0.25 else []:
                if pr["cat"] not in sim.CATS:
                    continue
                x = sim.col(own, pi, pr["cat"])
                over = float((x > pr["line"]).mean())
                priced = [(b["o"], b.get("b")) for b in pr.get("books", []) if b.get("o") is not None]
                best, best_b = max(priced, default=(None, None))
                # the chance the board colours by: sims blended with the price (props_bt.py), P/R/A stats only
                p = (PL.blend(over, PL.calibrate(pr["cat"], over), PL.dec(best), PL.BOOKS.get(best_b, "fanduel"), pr["cat"])
                     if best is not None and pr["cat"] in PL.LEG_CATS else None)
                offer = {"cat": pr["cat"], "line": pr["line"], "over": round(over, 4), "main": bool(pr.get("main")),
                         "med": float(np.median(x)), "best_o": best, "p": None if p is None else round(p, 4)}
                if pr["line"] % 1 == 0:
                    offer["push"] = round(float((x == pr["line"]).mean()), 4)
                offers.append(offer)
            players.append({"pid": str(pid), "n": names.get(str(pid), str(pid)), "t": side.team, "p": pos.get(str(pid), ""),
                            "min": round(m_play, 1), "plays": round(plays, 3), "s": line, "props": offers})
        team[side.team] = {c: round(float(v.mean()), 1) for c, v in tot.items()}
    players.sort(key=lambda r: (r["t"] != home, -r["s"]["pts"]["m"]))
    top = Counter(zip(h.tolist(), a.tolist())).most_common(6)
    out = {"id": meta["id"], "game_id": meta.get("game_id", meta["id"]), "home": home, "away": away,
           "date": meta["date"], "time": meta.get("time"), "sims": n, "win": win,
           "score": {"home": {"m": round(float(h.mean()), 1), "q": pct(h)}, "away": {"m": round(float(a.mean()), 1), "q": pct(a)},
                     "total": {"m": round(float(total.mean()), 1), "q": pct(total)},
                     "margin": {"m": round(float(margin.mean()), 1), "q": pct(margin)}},
           "top_scores": [{"home": int(x), "away": int(y), "p": round(c / n, 4)} for (x, y), c in top],
           "margin_hist": np.bincount(np.clip(margin, -40, 40) + 40, minlength=81).tolist(),
           "total_hist": np.bincount(np.clip(total - 150, 0, 150), minlength=151).tolist(), "total_lo": 150,
           "team": team, "players": players, "out": meta.get("out", {})}
    if market:
        out["market"] = {"spread": market["spread"], "total": market["total"], "ml_home": market.get("ml_home"),
                         "ml_away": market.get("ml_away"), "book": market.get("book")}
    return out


def attach_pick(s, proj_margin, raw, actual=None):
    m = s.get("market") or {}
    if proj_margin is None:
        s["pick"], s["proj"] = None, None
        return s
    total = s["score"]["total"]["m"]
    s["proj"] = {"margin": round(proj_margin, 1), "raw": round(raw, 1),
                 "home": round((total + proj_margin) / 2, 1), "away": round((total - proj_margin) / 2, 1)}
    pick = spread_pick(s["home"], s["away"], proj_margin, m.get("spread"))
    if actual and pick:
        pick["result"] = grade_spread(pick, actual["home"] - actual["away"], m["spread"])
    s["pick"] = {"spread": pick}
    return s


def build_slate(board, P, T, L, book, only=None, p_force=None):
    """The board's games as engine inputs: who dresses (injury report x Rotowire lineups x his
    place in the rotation), the starters, fill-in starters' minutes, each game's market.
    only: game ids to keep (default: every game on the board); p_force: {pid: chance he plays}
    laid over the injury report (nbadfs passes DraftKings' own OUT / Q tags)."""
    games_meta = [gm for gm in board.get("games", []) if only is None or gm["id"] in only]
    names = {pid: p["n"] for pid, p in board["players"].items()}
    pos = {pid: p.get("p", "") for pid, p in board["players"].items()}
    roster = {}
    for pid, p in board["players"].items():
        roster.setdefault(p["t"], []).append(int(pid))
    inj = {}
    for gm in board.get("injury_games", []):
        for team, rows in gm["teams"].items():
            for r in rows:
                if r.get("pid"):
                    inj[int(r["pid"])] = p_play_of(r.get("status"))
    inj.update(p_force or {})
    if not games_meta:
        return {"games": [], "metas": [], "markets": [], "games_meta": [], "names": names, "pos": pos,
                "roster": roster, "inj": inj, "starters": set(), "p_play": {}, "tag": {}}
    cur = P[(P.SEASON == data.CURRENT) & (P.MIN > 0)]
    played_in = cur.groupby("GAME_ID").PLAYER_ID.apply(set).to_dict()
    team_games = cur[["TEAM_ABBREVIATION", "GAME_DATE", "GAME_ID"]].drop_duplicates().sort_values("GAME_DATE")
    season_games = {t: list(zip(x.GAME_DATE, x.GAME_ID)) for t, x in team_games.groupby("TEAM_ABBREVIATION")}
    # Rotowire's expected lineups: the five starters play; listed players carry a play chance
    by_name = {(p["t"], norm_name(p["n"])): int(pid) for pid, p in board["players"].items()}
    starters, lineup_pct = set(), {}
    for lu in board.get("lineups", []):
        for key in ("away", "home"):
            team = lu[key]
            for k, pl in enumerate((lu.get("sides", {}).get(key) or {}).get("players", [])):
                pid = by_name.get((team, norm_name(pl.get("name") or "")))
                if pid is None:
                    continue
                lineup_pct[pid] = (pl.get("pct") or 0) / 100
                if k < 5 and (pl.get("pct") or 0) >= 50:
                    starters.add(pid)

    def rotation_chance(pid, date, recent):
        """How likely he gets into the game at all (coach's decision, not injury)."""
        if pid in starters:
            return 1.0
        if len(recent) >= 3:                       # this season's own record
            share = sum(pid in played_in.get(g_, ()) for g_ in recent) / len(recent)
            return max(share, 0.1)
        r_ = book.rates(pid, date)
        if r_ is None:
            return 0.5                             # rookie / no NBA games yet
        m = r_["min"]
        return 0.95 if m >= 24 else 0.85 if m >= 16 else 0.65 if m >= 10 else 0.4 if m >= 5 else 0.2
    games, metas, markets, p_play, tag = [], [], [], {}, {}
    for gm in games_meta:
        d = gm["date"]
        pp, mo, spot = {}, {}, set()
        for team in (gm["home"], gm["away"]):
            recent = [gid for played_date, gid in season_games.get(team, []) if played_date < d][-5:]
            for pid in roster.get(team, []):
                tag[pid] = min(inj.get(pid, 1.0), lineup_pct.get(pid, 1.0))      # the report's chance alone
                pp[pid] = tag[pid] * rotation_chance(pid, d, recent)
                if pid in starters:
                    # a fill-in starter (usual role under 26 min) plays ~0.30 x his usual + 19.7 on
                    # average (2,000+ official starts, 2024-26), but it swings a lot - widen his spread
                    m = (book.rates(pid, d) or {}).get("min", 0.0)
                    if m < 26.0:
                        mo[pid] = 0.30 * m + 19.7
                        spot.add(pid)
        g = sim.build_game(book, T, d, gm["home"], gm["away"],
                           {t: roster.get(t, []) for t in (gm["home"], gm["away"])}, pp, mo, starters=starters)
        for side in g.sides:
            for p in side.players:
                if p["pid"] in spot:
                    p["min_sd"] = max(p["min_sd"], 8.0)
        games.append(g)
        p_play.update(pp)
        metas.append(dict(gm, out={t: [names.get(str(p), str(p)) for p in roster.get(t, []) if pp.get(p, 1) == 0]
                                   for t in (gm["home"], gm["away"])}))
        markets.append(market_of(L, d, gm["home"], gm["away"]))
    return {"games": games, "metas": metas, "markets": markets, "games_meta": games_meta, "names": names, "pos": pos,
            "roster": roster, "inj": inj, "starters": starters, "p_play": p_play, "tag": tag}


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--sims", type=int, default=5000)
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = ap.parse_args()
    t0 = time.time()
    board = json.loads(config.BOARD_JSON.read_text(encoding="utf-8"))
    if not board.get("games"):
        print("No games on the board.")
        return
    P, T = data.player_logs(), data.team_logs()       # all seasons: the spread model reuses its cached rows
    L = data.all_lines(data.SEASONS)
    book = PR.PlayerBook(P)
    sl = build_slate(board, P, T, L, book)
    games, metas, markets, games_meta = sl["games"], sl["metas"], sl["markets"], sl["games_meta"]
    names, pos, roster, inj = sl["names"], sl["pos"], sl["roster"], sl["inj"]
    print(f"{len(games)} games x {args.sims:,} sims on {args.workers} workers...")
    base = int(datetime.now().strftime("%Y%m%d"))
    sim.anchor(games, markets, args.workers, base)
    res = sim.simulate(games, args.sims, args.workers, base)
    print(f"  simulated in {time.time() - t0:.0f}s")
    # spread model: ratings as of today, the availability-weighted rosters
    proj = M.project_games(P, T, L, games_meta, roster, {k: v for k, v in inj.items()})
    out_games, all_legs, game_par = [], [], {}
    for g, meta, mk, (sc, st) in zip(games, metas, markets, res):
        props = [p for p in board.get("props", []) if p.get("game") == meta["id"]]
        s = summarize(g, sc, st, meta, props, mk, names, pos)
        pr = proj.get((meta["date"], meta["home"], meta["away"]))
        attach_pick(s, pr["proj"] if pr else None, pr["pred"] if pr else 0.0)
        # prop parlays: three players' overs, per book (FanDuel, DraftKings), from this game's sims
        s["parlays"], s["value"] = {}, {}
        for book in PL.BOOKS:
            legs = PL.game_legs(g, st, props, names, meta["id"], book)
            all_legs += legs
            if len({lg["pid"] for lg in legs}) >= 3:
                s["parlays"][book] = PL.game_parlays(legs)
            s["value"][book] = PL.value_legs(legs)
        if s["parlays"]:
            game_par[meta["id"]] = s["parlays"]
        out_games.append(s)
        pk = (s.get("pick") or {}).get("spread")
        safe = (s["parlays"].get("FD") or {}).get("safe")
        print(f"  {s['away']:>3} @ {s['home']:<3}  sim {s['score']['away']['m']}-{s['score']['home']['m']}"
              f"  pick {pk['label'] + ' (edge ' + str(pk['edge']) + ')' if pk else '-'}"
              + (f"  parlay {safe['odds']:+d} {safe['p']:.0%}" if safe else ""))
    daily = PL.daily_parlays(game_par)
    tipoffs = {gm["id"]: datetime.fromisoformat(gm["tipoff"].replace("Z", "+00:00")) for gm in games_meta if gm.get("tipoff")}
    PL.log_picks(game_par, daily, tipoffs, all_legs)
    top20.log_picks(out_games, board.get("props", []), tipoffs, board=board)    # the day's top 20 sims (TOP 20 button)
    for d, books in daily.items():
        for book, pars in books.items():
            for kind, par in pars.items():
                if par:
                    print(f"  daily {d} {book} {kind}: {par['odds']:+d}, {par['p']:.0%} - "
                          + "; ".join(f"{lg['n']} {lg['line'] + 0.5:g}+ {lg['cat']}" for lg in par["legs"]))
    out = {"meta": {"sport": "nba", "sims": args.sims, "generated": datetime.now(config.ET).strftime("%Y-%m-%d %I:%M %p ET"),
                    "box": BOX, "date": games_meta[0]["date"], "parlay_bt": PL.backtest_note()},
           "games": out_games, "daily_parlays": daily}
    tmp = OUT_JSON.with_suffix(".tmp")
    tmp.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    tmp.replace(OUT_JSON)
    from .seal import seal_file
    seal_file(OUT_JSON)                      # readable only with the password (see seal.py)
    print(f"Wrote {OUT_JSON.name} ({OUT_JSON.stat().st_size / 1e6:.1f} MB) in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
