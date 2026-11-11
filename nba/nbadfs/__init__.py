"""DraftKings NBA Classic lineups from the game sims.

    slate      the day's salary file (dfs/NBA<MMDDYYYY>.csv) matched to the board's players
    project    every player's DraftKings points in each sim of tonight's games, pulled toward the prop market
    optimize   exact lineup solver (salary cap, the eight roster slots)
    contest    a simulated field and tournament: ownership, cash rate, return per lineup, the 10-lineup set
    run        python -m nbadfs.run  (update.py runs it last)
    grade      last night's lineups against the real box scores
"""
