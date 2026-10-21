"""Daily refresh for the NFL board: nflverse stats, snaps, rosters, schedule and
injuries, plus FanDuel and Underdog prop lines, written to
lol-site/public/nfl_board.json for the site's NFL tab.

Run from anywhere in the repo:

    python nfl/update.py              # everything
    python nfl/update.py --no-props   # skip the sportsbooks
    python nfl/update.py --refresh    # also re-download cached past seasons

Then commit lol-site/public/nfl_board.json and push: Vercel serves it as a
static file and never runs this script.
"""
import argparse
import sys
import time

from nflprops import books, build, config, source


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--no-props", action="store_true")
    ap.add_argument("--refresh", action="store_true")
    args = ap.parse_args()
    t0 = time.time()

    print("Schedule...")
    sched = source.schedule()
    print("Weekly player stats...")
    weekly = source.weekly_stats(args.refresh)
    print(f"  {len(weekly):,} player-games across {sorted(weekly.season.unique().tolist())}")
    snaps = source.snap_counts(args.refresh)
    players = source.roster()
    print(f"Rosters: {len(players)} skill players on {players.team.nunique()} teams")
    injuries = source.injuries()
    print(f"Injury report: {len(injuries)} entries")

    offers = []
    if not args.no_props:
        print("Prop lines...")
        offers = books.fetch_all()

    board = build.write_board(config.BOARD_JSON, players=players, weekly=weekly, snaps=snaps,
                              sched=sched, injuries=injuries, offers=offers)
    print(f"\nBoard: {len(board['players'])} players, {len(board['props'])} prop lines, "
          f"{len(board['games'])} games -> {config.BOARD_JSON.relative_to(config.ROOT.parent)}")
    if board["meta"]["unmatched"]:
        print(f"{len(board['meta']['unmatched'])} book names didn't match a roster player "
              f"(add fixes to NAME_ALIASES in nflprops/config.py):")
        for n in board["meta"]["unmatched"][:15]:
            print("   ", n)
    print(f"Done in {time.time() - t0:.0f}s.")


if __name__ == "__main__":
    main()
