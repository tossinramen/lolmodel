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

## Sources

- **nflverse** (free): weekly player stats, snap counts, rosters, injury report
  for 2024-2026, and the schedule from `nflverse/nfldata`. Past seasons are
  cached after the first pull; the current season is re-downloaded each run.
- **FanDuel / Underdog**: player prop lines for the coming week (passing,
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
