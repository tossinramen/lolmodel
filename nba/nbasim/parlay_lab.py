"""Parlay lab: which legs and which parlays hit, on real prices.

Two seasons of priced games (props_bt's legs: every FanDuel / DraftKings over with the sims' chance,
the price and the result). 2025-26 is where patterns are looked for - with each day's chances from a
blend fit only on earlier days - and 2024-25 (never used to fit anything) is where they must hold up.

  legs     every over at 1.10-3.00: how often it hit vs the chance we gave it, and the return at the
           book's price, by stat, starter or bench, price, minutes, the team's spread, the game total
  parlays  every same-game three-leg parlay in the safe window (+100 to +150) - not just the one we'd
           pick - by shape: even legs vs one long leg, starters only, stat mix, one team or both

    python -m nbasim.parlay_lab        # tables here, CSVs in nba/data/exports/

Parlays from one game share players and outcomes, so the honest sample size is the number of games
(the +/- on each gap is over games, not parlays).
"""
import itertools
import sys
import time

import numpy as np
import pandas as pd

from . import data, model as M
from . import params as PR
from . import parlay as PL
from . import props_bt as B
from .parlay_test import SAFE, load_sims, walk_forward

EXPORT = data.CACHE.parent / "exports"
STARTERS = data.CACHE / "starters.parquet"
LEG_ODDS = (1.10, 3.0)
PER_GAME = 400            # parlays sampled per game and book (all of them when fewer)


# ------------------------------------------------------------------ inputs
def starters(gids):
    """(game_id, player_id) -> started, from the official box scores (lineups are out ~30 min before tip)."""
    from nba_api.stats.endpoints import boxscoretraditionalv3
    have = pd.read_parquet(STARTERS) if STARTERS.exists() else pd.DataFrame(columns=["game_id", "pid", "starter"])
    todo = sorted(set(gids) - set(have.game_id))
    rows = []
    for i, g in enumerate(todo):
        for attempt in range(3):
            try:
                df = boxscoretraditionalv3.BoxScoreTraditionalV3(game_id=g, timeout=30).get_data_frames()[0]
                rows += [{"game_id": g, "pid": int(r.personId), "starter": bool(str(r.position or "").strip())}
                         for r in df.itertuples()]
                break
            except Exception as e:                      # stats.nba.com is flaky: wait and retry
                time.sleep(3 + 5 * attempt)
                if attempt == 2:
                    print(f"  box score {g}: {e}")
        time.sleep(0.6)
        if (i + 1) % 50 == 0:
            print(f"  starters: {i + 1}/{len(todo)} games", flush=True)
    if rows:
        have = pd.concat([have, pd.DataFrame(rows)], ignore_index=True)
        have.to_parquet(STARTERS)
    return have


def features(L, season):
    """Add the leg's context: starter, projected minutes, the team's spread, the game total, home/away."""
    i = data.SEASONS.index(season)
    P = data.player_logs(data.SEASONS[max(0, i - 2):i + 1])
    T, L0 = data.team_logs(data.SEASONS[max(0, i - 1):i + 1]), data.all_lines(data.SEASONS[max(0, i - 1):i + 1])
    G = M.build_games(P, T, L0).set_index("game_id")
    team = P.drop_duplicates(["GAME_ID", "PLAYER_ID"]).set_index(["GAME_ID", "PLAYER_ID"]).TEAM_ABBREVIATION
    st = starters(L.game_id.unique()).drop_duplicates(["game_id", "pid"]).set_index(["game_id", "pid"]).starter
    book = PR.PlayerBook(P)
    keys = L[["game_id", "pid", "date"]].drop_duplicates()
    proj = {(r.game_id, r.pid): (book.rates(r.pid, r.date) or {}).get("min", np.nan) for r in keys.itertuples()}
    L = L.assign(
        team=[team.get((g, p)) for g, p in zip(L.game_id, L.pid)],
        starter=[st.get((g, p)) for g, p in zip(L.game_id, L.pid)],
        proj_min=[proj.get((g, p)) for g, p in zip(L.game_id, L.pid)])
    home = L.game_id.map(G.home)
    hl = L.game_id.map(G.home_line)
    L["home_side"] = L.team == home
    L["team_line"] = np.where(L.home_side, hl, -hl)              # - = his team favoured
    L["game_total"] = L.game_id.map(G.total)
    return L


def bands(L):
    L["stat"] = L.cat.map({"pts": "points", "reb": "rebounds", "ast": "assists", "pr": "pts+reb",
                           "pa": "pts+ast", "ra": "reb+ast", "pra": "pts+reb+ast"})
    L["odds_band"] = pd.cut(L.d, [1.10, 1.25, 1.45, 1.70, 2.10, 3.01], right=False,
                            labels=["1.10-1.25 (-1000 to -400)", "1.25-1.45 (-400 to -225)", "1.45-1.70 (-225 to -140)",
                                    "1.70-2.10 (-140 to +110)", "2.10-3.00 (+110 to +200)"])
    L["role"] = np.where(L.starter == True, "starter", np.where(L.starter == False, "bench", "?"))  # noqa: E712
    L["minutes"] = pd.cut(L.proj_min, [0, 20, 26, 32, 48], labels=["under 20", "20-26", "26-32", "32+"])
    L["team_spread"] = pd.cut(L.team_line, [-40, -8.5, -2.5, 2.5, 8.5, 40],
                              labels=["fav by 9+", "fav by 3-8", "close (within 2.5)", "dog by 3-8", "dog by 9+"])
    L["total"] = pd.cut(L.game_total, [0, 220, 232, 400], labels=["under 220", "220-232", "232+"])
    L["venue"] = np.where(L.home_side, "home", "away")
    return L


def legs_of(season):
    if season == "2025-26":
        L = walk_forward(pd.read_parquet(B.OUT / "legs_raw_2025-26.parquet"),
                         pd.read_parquet(B.OUT / "legs_raw_2024-25.parquet")).rename(columns={"p_wf": "p"})
    else:                                     # the live blend, fit on 2025-26: out of sample for 2024-25
        L = pd.read_parquet(B.OUT / f"legs_raw_{season}.parquet")
        L["p"] = [PL.blend(r.p_sim, r.p_cal, r.d, r.book, r.cat) for r in L.itertuples()]
    L = L[(L.side == "Over") & L.d.between(*LEG_ODDS) & (L.play >= PL.MIN_PLAY)].copy()
    return bands(features(L, season))


# ------------------------------------------------------------------ legs
def leg_table(L, by):
    rows = []
    for k, x in L.groupby(by, observed=True):
        u = np.where(x.hit == 1, x.d - 1, -1.0)
        g = x.assign(e=x.hit - x.p).groupby("game_id").e.mean()      # gap per game
        rows.append({by: k, "legs": len(x), "games": x.game_id.nunique(), "chance": x.p.mean(), "hit": x.hit.mean(),
                     "gap": x.hit.mean() - x.p.mean(), "gap_se": g.std() / max(len(g), 1) ** 0.5, "return": u.mean()})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ the parlay universe
def universe(L, S, rng):
    """Every same-game 3-leg parlay (3 players) in the safe window, sampled to PER_GAME per game and book."""
    out = []
    # the picker's own pool: per player and price band, the two legs with the best p x price
    band = pd.cut(L.d, [1.0, 1.2, 1.4, 1.7, 2.2, 9.9], right=False, labels=False)
    pool = L[L.p >= 0.3].assign(band=band, val=L.p * L.d).sort_values("val", ascending=False)
    pool = pool.groupby(["game_id", "book", "pid", "band"]).head(2)
    for (g, book), x in pool.groupby(["game_id", "book"]):
        x = x.reset_index(drop=True)
        if x.pid.nunique() < 3:
            continue
        idx = np.array(list(itertools.combinations(range(len(x)), 3)), dtype=np.int32)
        pid, d = x.pid.to_numpy(), x.d.to_numpy()
        a, b, c = idx.T
        D = d[a] * d[b] * d[c]
        ok = (pid[a] != pid[b]) & (pid[a] != pid[c]) & (pid[b] != pid[c]) & (D >= SAFE[0]) & (D <= SAFE[1])
        idx = idx[ok]
        if len(idx) > PER_GAME:
            idx = idx[rng.choice(len(idx), PER_GAME, replace=False)]
        arr = S[g]
        hits = [(arr[int(p)][cat] > line) & arr[int(p)]["on"] for p, cat, line in zip(x.pid, x.cat, x.line)]
        ons = [arr[int(p)]["on"] for p in x.pid]
        for i, j, k in idx:
            on = ons[i] & ons[j] & ons[k]
            ps = [hits[q][on].mean() for q in (i, j, k)]
            f = float(np.clip((hits[i] & hits[j] & hits[k])[on].mean() / max(np.prod(ps), 1e-9), *PL.CORR)) \
                if on.sum() >= 200 and min(ps) > 0 else 1.0
            legs = x.iloc[[i, j, k]]
            ds = np.sort(legs.d.to_numpy())
            out.append({"game_id": g, "date": legs.date.iloc[0], "book": book, "odds": float(np.prod(ds)),
                        "chance": float(legs.p.prod() * f), "hit": float(legs.hit.prod()),
                        "shortest": ds[0], "longest": ds[-1], "spread_ratio": ds[-1] / ds[0],
                        "starters": int((legs.starter == True).sum()), "teams": legs.team.nunique(),  # noqa: E712
                        "stats": "+".join(sorted(legs.cat)), "combos": int(legs.cat.isin(["pr", "pa", "ra", "pra"]).sum()),
                        "has_ast": bool((legs.cat == "ast").any()), "all_points": bool((legs.cat == "pts").all()),
                        "min_proj": float(legs.proj_min.min()),
                        "legs": " | ".join(f"{r.name} {r.line + 0.5:g}+ {r.cat} ({int(r.price):+d})" for r in legs.itertuples())})
    U = pd.DataFrame(out)
    U["shape"] = pd.cut(U.spread_ratio, [1, 1.2, 1.45, 10],
                        labels=["even (legs within 20%)", "mixed", "lopsided (one long, two short)"])
    U["lineup"] = U.starters.map({3: "3 starters", 2: "2 starters + 1 bench", 1: "1 starter", 0: "no starters"})
    U["mix"] = np.select([U.all_points, U.combos == 3, U.combos == 0], ["all points", "all combos (PRA etc.)",
                                                                       "single stats"], "singles + combos")
    U["one_team"] = np.where(U.teams == 1, "all one team", "both teams")
    return U


def parlay_table(U, by):
    rows = []
    for k, x in U.groupby(by, observed=True):
        g = x.assign(e=x.hit - x.chance).groupby("game_id").e.mean()
        u = np.where(x.hit == 1, x.odds - 1, -1.0)
        rows.append({by: k, "parlays": len(x), "games": x.game_id.nunique(), "chance": x.chance.mean(),
                     "hit": x.hit.mean(), "gap": x.hit.mean() - x.chance.mean(),
                     "gap_se": g.std() / max(len(g), 1) ** 0.5, "return": u.mean()})
    return pd.DataFrame(rows)


def show(title, tabs, key):
    """Side by side: the discovery season, then the check season."""
    a, b = tabs
    n_col = "legs" if "legs" in a else "parlays"
    m = a.merge(b, on=key, how="outer", suffixes=("", "_24"))
    fmt = lambda v, f: format(v, f) if v == v else "-"
    print(f"\n{title}")
    print(f"  {'':<34}{'--- 2025-26 (discovery) ---':^52}  {'--- 2024-25 (check) ---':^34}")
    print(f"  {'':<34}{n_col:>8} {'chance':>7} {'hit':>6} {'gap':>15} {'return':>8}  {n_col:>8} {'hit':>6} {'gap':>7} {'return':>8}")
    for r in m.to_dict("records"):
        gap = f"{r['gap']:+.1%} ±{r['gap_se']:.1%}" if r["gap"] == r["gap"] else "-"
        print(f"  {str(r[key]):<34}{fmt(r[n_col], '>8.0f')} {fmt(r['chance'], '>7.1%')} {fmt(r['hit'], '>6.1%')} "
              f"{gap:>15} {fmt(r['return'], '>+8.1%')}  {fmt(r[n_col + '_24'], '>8.0f')} {fmt(r['hit_24'], '>6.1%')} "
              f"{fmt(r['gap_24'], '>+7.1%')} {fmt(r['return_24'], '>+8.1%')}")


def main():
    sys.stdout.reconfigure(errors="replace")
    t0 = time.time()
    rng = np.random.default_rng(7)
    Ls = {s: legs_of(s) for s in ("2025-26", "2024-25")}
    print(f"legs (overs at 1.10-3.00): 2025-26 {len(Ls['2025-26']):,}, 2024-25 {len(Ls['2024-25']):,}  ({time.time() - t0:.0f}s)")
    for key, title in (("stat", "LEGS BY STAT"), ("role", "LEGS: STARTER OR BENCH (official starting lineups)"),
                       ("odds_band", "LEGS BY PRICE"), ("minutes", "LEGS BY PROJECTED MINUTES"),
                       ("team_spread", "LEGS BY HIS TEAM'S SPREAD"), ("total", "LEGS BY GAME TOTAL"),
                       ("venue", "LEGS: HOME OR AWAY")):
        show(title, [leg_table(Ls[s], key) for s in ("2025-26", "2024-25")], key)
    Us = {}
    for s, L in Ls.items():
        S = load_sims(L.game_id.unique())
        Us[s] = universe(L, S, rng)
    print(f"\nsafe-window parlays sampled: 2025-26 {len(Us['2025-26']):,} ({Us['2025-26'].game_id.nunique()} games), "
          f"2024-25 {len(Us['2024-25']):,} ({Us['2024-25'].game_id.nunique()} games)")
    for key, title in (("shape", "PARLAYS BY SHAPE (longest leg / shortest leg)"), ("lineup", "PARLAYS BY STARTERS"),
                       ("mix", "PARLAYS BY STAT MIX"), ("one_team", "PARLAYS: ONE TEAM OR BOTH")):
        show(title, [parlay_table(Us[s], key) for s in ("2025-26", "2024-25")], key)
    EXPORT.mkdir(parents=True, exist_ok=True)
    cols = ["date", "game_id", "book", "name", "team", "stat", "line", "price", "d", "p", "p_sim", "p_impl", "hit",
            "actual", "role", "proj_min", "team_line", "game_total", "venue", "odds_band"]
    for s, L in Ls.items():
        L[cols].rename(columns={"name": "player", "d": "decimal", "p": "our_chance", "p_sim": "sims_chance",
                                "p_impl": "book_chance"}).to_csv(EXPORT / f"legs_{s}.csv", index=False)
        Us[s].to_csv(EXPORT / f"parlay_universe_{s}.csv", index=False)
    print(f"\nCSVs: {EXPORT}  (legs_<season>.csv, parlay_universe_<season>.csv)  done in {time.time() - t0:.0f}s")


if __name__ == "__main__":
    main()
