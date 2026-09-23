"""Overlay gol.gg's all-time champion pools onto the match-data pools.

gol.gg is treated as the source of truth for every player it knows. The
match-data pools built by build_player_champions.py stay underneath as the
fallback, because gol.gg's roster is much smaller than the match data's: 494 of
the 2125 roster slots on the site (23%, spread over 196 of 425 teams) belong to
players gol.gg has no page for, and those would render blank if gol.gg simply
replaced the lot.

Games played *after* the scrape are layered on top from the current-season CSV,
keyed off `scraped_at` in the scrape cache, so re-running after a data refresh
adds +1 per new game without ever double counting what gol.gg already includes.

Inputs
  data/player_champions.csv           match-data baseline (build_player_champions.py)
  data/golgg_player_champions.json    scrape cache (scrape_golgg_players.py)
  data/golgg_players.json             {id: display name}
  data/lol_data_2026_cleaned.csv      current season, for the post-scrape delta

Output
  model/artifacts/player_stats.json   {"player|champ": [winrate, games]}
  data/player_champions_final.csv     same rows, with a `source` column

Rebuilt from its inputs every run, so it is safe to run repeatedly.

Run:  python scripts/apply_golgg_overlay.py
      python scripts/apply_golgg_overlay.py --player 113
"""
import argparse
import json
import os
import re
import sys
from collections import defaultdict

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
ARTIFACTS = os.path.join(BASE, "model", "artifacts")

BASELINE_CSV = os.path.join(DATA, "player_champions.csv")
GOLGG_CHAMPS = os.path.join(DATA, "golgg_player_champions.json")
GOLGG_NAMES = os.path.join(DATA, "golgg_players.json")
CURRENT_CSV = os.path.join(DATA, "lol_data_2026_cleaned.csv")
JSON_OUT = os.path.join(ARTIFACTS, "player_stats.json")
CSV_OUT = os.path.join(DATA, "player_champions_final.csv")

# Must match model/serve.py exactly or the site's lookups miss.
ALIASES = {"nunuwillump": "nunu", "wukong": "monkeyking", "renataglasc": "renata"}


def norm_champ(name):
    key = re.sub(r"[^a-z]", "", str(name or "").lower())
    return ALIASES.get(key, key)


def norm_player(name):
    return str(name or "").strip().lower()


def load_golgg():
    with open(GOLGG_CHAMPS, encoding="utf-8") as fh:
        blob = json.load(fh)
    with open(GOLGG_NAMES, encoding="utf-8") as fh:
        names = json.load(fh)
    scraped_at = blob.get("scraped_at")
    pools = defaultdict(dict)          # player -> champ -> [games, wins, kda]
    for pid, champs in blob.get("players", {}).items():
        player = norm_player(names.get(pid))
        if not player or not champs:
            continue
        for raw_key, c in champs.items():
            champ = ALIASES.get(raw_key, raw_key)
            games = int(c.get("games") or 0)
            if games <= 0:
                continue
            wins = c.get("wins")
            if wins is None:
                wins = int(round((c.get("winrate") or 0.0) * games))
            # A player can appear twice under names that differ only by case;
            # keep the larger sample rather than letting the later one win.
            prev = pools[player].get(champ)
            if prev and prev[0] >= games:
                continue
            pools[player][champ] = [games, int(wins), c.get("kda")]
    return pools, scraped_at


def post_scrape_delta(scraped_at):
    """Games in the current-season CSV played strictly after the scrape."""
    delta = defaultdict(lambda: [0, 0])          # (player, champ) -> [games, wins]
    if not scraped_at or not os.path.exists(CURRENT_CSV):
        return delta, 0
    df = pd.read_csv(CURRENT_CSV, low_memory=False)
    if "date" not in df.columns:
        return delta, 0
    recent = df[df["date"].astype(str) > str(scraped_at)]
    for i in range(1, 11):
        pcol, ccol, rcol = (f"player{i}_playername", f"player{i}_champion",
                            f"player{i}_result")
        if pcol not in recent.columns:
            continue
        for player, champ, res in zip(recent[pcol], recent[ccol], recent[rcol]):
            p, c = norm_player(player), norm_champ(champ)
            if not p or not c:
                continue
            d = delta[(p, c)]
            d[0] += 1
            d[1] += 1 if pd.to_numeric(res, errors="coerce") == 1 else 0
    return delta, len(recent)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--player", help="print one player's merged pool and exit")
    args = ap.parse_args()

    base = pd.read_csv(BASELINE_CSV)
    gg, scraped_at = load_golgg()
    delta, n_recent = post_scrape_delta(scraped_at)

    print(f"gol.gg players scraped   : {len(gg)}   (scraped_at {scraped_at})")
    print(f"match-data baseline rows : {len(base)}")
    print(f"current-season games after the scrape: {n_recent}")

    rows = []
    # 1) every player gol.gg knows -> gol.gg numbers, plus anything since.
    for player, champs in gg.items():
        for champ, (games, wins, kda) in champs.items():
            dg, dw = delta.get((player, champ), (0, 0))
            rows.append((player, champ, games + dg, wins + dw, kda, "golgg"))
    # 2) new champions a gol.gg player has only picked since the scrape.
    for (player, champ), (dg, dw) in delta.items():
        if player in gg and champ not in gg[player]:
            rows.append((player, champ, dg, dw, None, "golgg+new"))
    # 3) everyone gol.gg has no page for -> match-data pools, untouched.
    fallback = 0
    for r in base.itertuples(index=False):
        player, champ = norm_player(r.Player), norm_champ(r.Champion)
        if player in gg:
            continue
        rows.append((player, champ, int(r.Games), int(r.Wins), r.KDA, "matchdata"))
        fallback += 1

    out = {}
    for player, champ, games, wins, _kda, _src in rows:
        if games <= 0:
            continue
        out[f"{player}|{champ}"] = [round(wins / games, 4), games]

    if args.player:
        key = norm_player(args.player)
        mine = sorted(((k.split("|", 1)[1], v) for k, v in out.items()
                       if k.split("|", 1)[0] == key), key=lambda x: -x[1][1])
        print(f"\n{key}: {len(mine)} champions, "
              f"{sum(v[1] for _, v in mine)} games")
        for c, v in mine:
            print(f"   {c:<18}{v[1]:>4} games  {v[0]*100:>5.1f}%")
        return

    with open(JSON_OUT, "w", encoding="utf-8") as fh:
        json.dump(out, fh)
    pd.DataFrame(rows, columns=["Player", "Champion", "Games", "Wins",
                                "KDA", "Source"]).to_csv(CSV_OUT, index=False)

    src = defaultdict(int)
    for *_x, s in rows:
        src[s] += 1
    print(f"\nwrote {JSON_OUT}  ({len(out)} player|champ keys)")
    print(f"wrote {CSV_OUT}")
    print(f"  rows by source: {dict(src)}")
    print(f"  players from gol.gg: {len(gg)}   "
          f"players kept from match data: "
          f"{len(set(r[0] for r in rows if r[5] == 'matchdata'))}")


if __name__ == "__main__":
    main()
