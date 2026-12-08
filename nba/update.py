"""Daily refresh: pulls rosters, every game log, schedule and prop lines, then
rebuilds lol-site/public/board.json, which the site's NBA tab fetches as
/board.json. `npm run dev` reloads open tabs when this finishes.

Run from anywhere in the repo:

    python nba/update.py                  # nba_api, falls back to Basketball-Reference
    python nba/update.py --source bbref   # force the Basketball-Reference (pydoll) scraper
    python nba/update.py --no-props       # skip sportsbook lines
    python nba/update.py --refresh        # also re-download cached past seasons
    python nba/update.py --no-sims        # board only: skip the game sims (nbasim.past + nbasim.run)
    python nba/update.py --no-dfs         # skip the DraftKings lineups

Then commit lol-site/public/board.json and push: Vercel serves that file as a
static asset and never runs this script.

DraftKings lineups: save the day's salary export in dfs/ and this run ends by grading
earlier slates and building today's cash + tournament lineups into dfs/out/ (see nbadfs/run.py).
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime

import pandas as pd

from nbaprops import books, build, config, nba_source, rotowire

BOARD_JSON = config.BOARD_JSON
POS_CACHE = config.CACHE_DIR / "positions.json"


def load_nba(refresh):
    print(f"Rosters ({config.CURRENT_SEASON}) from nba_api...")
    players = nba_source.get_players(config.CURRENT_SEASON)
    print(f"  {len(players)} players on {players.team.nunique()} teams")

    frames = []
    for season in config.SEASONS:
        cache = config.CACHE_DIR / f"nba_logs_{season}.csv"
        if season != config.CURRENT_SEASON and cache.exists() and not refresh:
            df = pd.read_csv(cache, dtype={"player_id": str, "game_id": str})
            print(f"Game logs {season}: {len(df)} player-games (cached)")
        else:
            df = nba_source.get_game_logs(season)
            print(f"Game logs {season}: {len(df)} player-games")
            if season != config.CURRENT_SEASON and len(df):
                cache.parent.mkdir(parents=True, exist_ok=True)
                df.to_csv(cache, index=False)
        frames.append(df)
    logs = pd.concat([f for f in frames if len(f)], ignore_index=True)
    positions = nba_source.get_positions(config.SEASONS)
    return players, logs, positions


def load_bbref():
    from nbaprops import bbref_source
    print("Scraping Basketball-Reference with pydoll (this takes a while; cached pages are skipped)...")
    players, logs = bbref_source.get_players_and_logs()
    print(f"  {len(players)} players, {len(logs)} player-games")
    positions = dict(zip(players.player_id, players.pos))
    return players, logs, positions


def load_offers(today):
    offers = books.fetch_all()
    if not any(o["main"] and build.et_date(o["tipoff"]) == today.isoformat() for o in offers):
        print("No main prop lines for today's slate. Retrying the books in 30 seconds.", flush=True)
        time.sleep(30)
        retry = books.fetch_all()
        def book_game(offer):
            return offer["book"], build.et_date(offer["tipoff"]), offer["away"], offer["home"]

        refreshed = {book_game(o) for o in retry}
        offers = [o for o in offers if book_game(o) not in refreshed] + retry
    return offers


def main():
    sys.stdout.reconfigure(errors="replace")  # Windows consoles choke on accented names
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", choices=["auto", "nba", "bbref"], default="auto")
    ap.add_argument("--no-props", action="store_true")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--no-sims", action="store_true")
    ap.add_argument("--no-dfs", action="store_true")
    args = ap.parse_args()
    t0 = time.time()

    source = "nba_api"
    if args.source == "bbref":
        players, logs, positions = load_bbref()
        source = "basketball-reference"
    else:
        try:
            players, logs, positions = load_nba(args.refresh)
        except Exception as e:
            if args.source == "nba":
                raise
            print(f"nba_api failed ({type(e).__name__}: {e}); switching to Basketball-Reference.")
            players, logs, positions = load_bbref()
            source = "basketball-reference"

    today = datetime.now(config.ET).date()
    try:
        schedule = nba_source.get_schedule(config.CURRENT_SEASON, today)
        print(f"Schedule: {len(schedule)} games in the next {config.LOOKAHEAD_DAYS} days")
    except Exception as e:
        print(f"Schedule unavailable ({type(e).__name__}); using the books' game list instead.")
        schedule = []

    offers = []
    if not args.no_props:
        print("Prop lines...")
        offers = load_offers(today) if any(g["date"] == today.isoformat() for g in schedule) else books.fetch_all()

    # Today's lineups and the injury report. Best-effort: a Rotowire hiccup
    # must not cost us the whole refresh.
    lineups, injuries = [], []
    try:
        lineups = rotowire.lineups()
        print(f"Rotowire lineups: {len(lineups)} games "
              f"({sum(1 for g in lineups for s in g['sides'].values() if s['status'] == 'confirmed')} "
              f"confirmed sides)")
    except Exception as e:
        print(f"  lineups failed ({type(e).__name__}: {e})")
    try:
        injuries = rotowire.injuries()
        print(f"Rotowire injuries: {len(injuries)} players")
    except Exception as e:
        print(f"  injuries failed ({type(e).__name__}: {e})")

    pos_cache = json.loads(POS_CACHE.read_text()) if POS_CACHE.exists() else {}
    board = build.write_board(BOARD_JSON, players=players, logs=logs, positions=positions,
                              schedule=schedule, offers=offers, source=source, ud_pos_cache=pos_cache,
                              lineups=lineups, injuries=injuries)
    POS_CACHE.parent.mkdir(parents=True, exist_ok=True)
    POS_CACHE.write_text(json.dumps(pos_cache))
    logs.sort_values(["game_date", "player_name"]).to_csv(config.DATA_DIR / "gamelogs.csv", index=False)

    print(f"\nBoard: {len(board['players'])} players, {len(board['props'])} prop lines, "
          f"{len(board['games'])} games -> {BOARD_JSON.relative_to(config.ROOT.parent)}")
    print(f"All game logs -> "
          f"{(config.DATA_DIR / 'gamelogs.csv').relative_to(config.ROOT.parent)}")
    if board["meta"]["unmatched"]:
        print(f"{len(board['meta']['unmatched'])} book names didn't match a roster player "
              f"(add fixes to NAME_ALIASES in nbaprops/config.py):")
        for n in board["meta"]["unmatched"][:15]:
            print("   ", n)
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    if not args.no_sims:
        # last night's games into Past Sims, then today's slate (both read the board just written)
        for mod in ("nbasim.past", "nbasim.run"):
            print(f"\npython -m {mod}...", flush=True)
            subprocess.run([sys.executable, "-m", mod], cwd=config.ROOT, env=env, check=True)
    # shot chart / shot types / fouls for the player page (ESPN play-by-play; new games only).
    # A failure here must not cost the board and sims above.
    print("\npython -m nbaprops.espn_shots...", flush=True)
    r = subprocess.run([sys.executable, "-m", "nbaprops.espn_shots"], cwd=config.ROOT, env=env)
    if r.returncode:
        print(f"  nbaprops.espn_shots failed (exit {r.returncode}); the board and sims are unaffected.")
    if not args.no_dfs:
        # DraftKings: grade earlier slates, then today's lineups from the salary file in dfs/.
        # A failure here must not cost the board and sims above.
        for mod in ("nbadfs.grade", "nbadfs.run"):
            print(f"\npython -m {mod}...", flush=True)
            r = subprocess.run([sys.executable, "-m", mod], cwd=config.ROOT, env=env)
            if r.returncode:
                print(f"  {mod} failed (exit {r.returncode}); the board and sims are unaffected.")
    print(f"Done in {time.time() - t0:.0f}s. "
          f"View it with: cd lol-site && npm run dev  (NBA tab)")
    print("Commit lol-site/public (board.json, nba_sims.json, nba_past*) and push to update the live site.")


if __name__ == "__main__":
    main()
