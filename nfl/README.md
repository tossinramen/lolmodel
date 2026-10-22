# NFL board

The site's **NFL** tab. Same board as the NBA tab - the UI under
`lol-site/src/nba/` renders both, and everything football-specific (categories,
positions, table columns, usage = snap share, pace = plays per game) ships in
the `meta` block of the board file and is read through `lol-site/src/nba/lib/sport.js`.

| Where | What |
|---|---|
| `nfl/` (here) | Python: nflverse loaders, prop scrapers, board builder |
| `lol-site/public/nfl_board.json` | the generated board, **committed** (Vercel never runs this) |
| `nfl/data/cache/` | past-season downloads, gitignored |

## Daily use

From the repo root:

```
python nfl/update.py                 # ~30s
git add lol-site/public/nfl_board.json && git commit -m "nfl board" && git push
```

`--no-props` skips the sportsbooks; `--refresh` re-downloads cached past seasons.

## Sims, spread picks and prop parlays (`nfl/nflsim/`)

From `nfl/`, weekly:

```
python -m nflsim.run      # the week's games, 5,000 snap-by-snap sims each -> lol-site/public/nfl_sims.json
python -m nflsim.past     # finished weeks -> nfl_past.json (also grades logged parlays)
```

- **Spread pick** (`margin.py`): opponent-adjusted EPA ratings, starting QB, rest; the
  side of the spread the projection (pulled 40% toward a close game) favours. 2021-25
  regular seasons: 50.3% against closing lines and 50.2% against Tuesday lines (The Odds
  API history) - no edge at either time.
- **Prop parlays** (`parlay.py`): per game and per book (FanDuel, DraftKings), the three
  overs (rushing / receiving yards, receptions, anytime TD; alt ladders allowed) most
  likely to all hit at +100 to +150, and a bigger one at +250 to +450, plus the week's most
  likely same-game parlay of each kind (every parlay is three legs from one game). Leg chances blend the sims with the book's price per stat
  (`blend.json`, fit by `python -m nflsim.props_bt` on real 2025 FanDuel and DraftKings
  prices, 104 games). QB passing legs are left out: on passing yards and TDs the sims made
  the price worse. Backtest (out of fold): FanDuel safe 44/103 hit (43% vs 50% stated),
  bigger 33/103 (32% vs 29%); DraftKings safe 50/104 (48% vs 52%), bigger 30/104 (29% vs
  29%); returns -18% to +13% - break-even at best, better than parlays picked on price
  alone. Logged to `lol-site/public/nfl_parlays.json`, graded by `nflsim.past`.

## Sources

- **nflverse** (free): weekly player stats, snap counts, rosters, injury report
  for 2024-2026, and the schedule from `nflverse/nfldata`. Past seasons are
  cached after the first pull; the current season is re-downloaded each run.
- **FanDuel / DraftKings / Underdog**: player prop lines for the coming week (passing,
  rushing, receiving, receptions, combos, anytime TD, and alt ladders).

## Notes

- Seasons are named by the year they start: `2026` is the 2026-27 season.
- The injury report fills in through the week as teams post it (Thursday's
  game first). Statuses are the game designation once posted, else the
  practice note.
- Defence vs position uses this season once every team has 4+ games, else the
  last two seasons; groups are QB / RB (incl. FB) / WR / TE.
- If a book name does not match a roster player, update.py prints it; add a
  fix to `NAME_ALIASES` in `nflprops/config.py`.
