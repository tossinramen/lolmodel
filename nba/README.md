# NBA Prop Board

A local prop research board: every player on every 2026-27 NBA roster, every game they
played in 2025-26 (regular season, play-in, playoffs) plus 2026-27 as it happens, and
today's player prop lines and odds from FanDuel and Underdog.

This was a standalone app; it is now part of the lolmodel repo and shows up as the
site's **NBA** tab. The split:

| Where | What |
|---|---|
| `nba/` (here) | the Python side: scrapers, `update.py`, caches |
| `lol-site/src/nba/` | the React board (plain JSX, carried over as-is) |
| `lol-site/public/board.json` | the generated data, fetched by the page as `/board.json` |

Because Vercel builds from the repo and never runs `update.py`, **`board.json` is
committed**. Pushing it is what updates the live site.

## Setup (once)

```
pip install -r nba/requirements.txt     # from the repo root
cd lol-site && npm install
```

## Daily use

From the repo root:

```
python nba/update.py                    # stats + lines, then past + today's sims (~3 minutes)
git add lol-site/public && git commit -m "nba board" && git push
```

That push is what refreshes the deployed site. To look at it locally first:

```
cd lol-site && npm run dev              # http://localhost:5173 -> NBA tab
```

`npm run update:nba` from `lol-site/` is a shortcut for `python ../nba/update.py`.
Leave `npm run dev` running if you like: every time the board is rewritten, the open
page reloads with the new data. Each update pulls last night's games, so L5/L10/L20,
streaks and the 2026-27 column move forward automatically.

`python nba/update.py` options:

| Option | What it does |
|---|---|
| `--no-props` | skip the sportsbooks (stats only) |
| `--source bbref` | use the Basketball-Reference backup instead of nba_api |
| `--refresh` | re-download cached past seasons (normally pulled once) |
| `--no-sims` | board only: skip `nbasim.past` and `nbasim.run` |
| `--no-dfs` | skip the DraftKings lineups (`nbadfs.grade` and `nbadfs.run`, see below) |

## Game sims and spread picks (`nba/nbasim/`)

`update.py` runs both of these after the board; to run them alone, from `nba/`:

```
python -m nbasim.run        # upcoming games: 5,000 sims each -> lol-site/public/nba_sims.json (~2 min)
python -m nbasim.past       # finished games, 2025-26 on -> nba_past.json + nba_past/<week>.json
```

Commit `lol-site/public/nba_sims.json`, `nba_past.json` and `nba_past/`. On the NBA tab,
**▶ GAME SIMS** and **◷ PAST SIMS** open them; the prop table's **Sim** column shows the
sims' median for each posted line (green = sims go over, red = under).

- **Sim** (`engine.py`): possession by possession. Each player's minutes are drawn
  around his projection (questionable players may sit), a player on the floor uses
  each possession (turnover, free throws, a 2 or a 3) in proportion to his usage, and
  rebounds, assists, steals and blocks go to players by their own rates. Starters sit
  in blowouts. Each game is anchored to the market spread and total; a player's prop
  numbers come only from the sims he plays in (a prop is void if he sits).
- **Spread pick** (`model.py`): every player rated by ridge regression on game margins
  and on-court plus-minus per 100 possessions, pulled toward a box-score prior; the
  expected lineup's minutes-weighted rating, team form, rest and home court give a
  projected margin; the pick is the side of the spread it favours. Walk-forward
  against ESPN's closing lines, 2022-23 to 2025-26: 2635-2590 ATS (50.4%), winners
  63.6-68.9% vs the market favourite's 66.1-68.9%. Against ESPN's *opening* lines it
  goes 53.6% knowing who actually played and 51.9% using each team's previous-game roster
  (2023-26) - the live model sees the morning injury report, so somewhere between: bet
  picks early, before the line moves. When it is 70%+ sure of a winner it is right 80% of
  the time (36% of games), the same as the market favourite.
- **Data** (`data.py`, cached in `nba/data/sim/`): stats.nba.com player and team logs
  2019-20 on, ESPN closing spreads/totals/moneylines for every game.
- `python -m nbasim.model` re-runs the walk-forward evaluation; `python -m nbasim.tune`
  grids its settings; `python -m nbasim.backtest` grades the player lines (and refits
  the over-line calibration: `python -m nbasim.parlay --fit`).

### Prop parlays (`parlay.py`)

Every game gets two parlays per book (FanDuel, DraftKings - the board scrapes both for
free): **safe** (the three overs most likely to all hit at +100 to +150, for a daily boost) and **bigger**
(+250 to +450), plus the day's most likely same-game parlay of each kind (every parlay is three legs from one game).
Legs are points / rebounds / assists and their combos, main or alt lines, three
different players. A leg's chance blends the sims (recalibrated - they run a little hot
on overs) with the book's own price, weighted by a logistic fit on a season of real
prices and results (`blend.json`); the parlay's chance multiplies the legs' and adjusts
for how often they hit together in the sims. Picks are logged to
`lol-site/public/nba_parlays.json` before tip-off and graded by `nbasim.past`.

Backtest on real prices (`props_bt.py`; same-game returns use the three prices multiplied,
and the books' own same-game prices are a little lower):

| | 2025-26, 223 games (out of fold) | 2024-25, 79 games (never fit on) |
|---|---|---|
| FanDuel safe | 114 hit, 51% vs 49% stated, -2% | 36 hit, 46% vs 49%, -13% |
| FanDuel bigger | 63 hit, 28% vs 28%, -0% | 25 hit, 32% vs 28%, +11% |
| DraftKings safe | 115 hit, 52% vs 50%, -1% | 35 hit, 44% vs 48%, -15% |
| DraftKings bigger | 54 hit, 24% vs 28%, -15% | 12 hit, 15% vs 27%, -47% |

So the stated chances are honest and the parlays beat random ones at the same odds (picked
on price alone: -10% to -42%), but they are not a proven profit. Single overs the blend rates
3%+ above the price did better: +7% (FD, 1,071 bets) / +6% (DK) in 2025-26 and +28% / +12% in
2024-25, on small samples (many bets share a player-game) - those are listed under each
game's parlays. The blend beat the price alone out of sample (log loss 0.5605 vs 0.5629
for the price refit on 2024-25 itself).

### Historical odds (`odds_api.py`, The Odds API)

Used only for backtests - the daily board never spends credits. Key: `ODDS_API_KEY` in
the repo's `.env`. Every response is cached in `nba/data/odds_api/` (paid once; cost per
call in `ledger.csv`). Pulled, an hour before tip, for FanDuel, DraftKings, Pinnacle and
seven other books:

| File | What |
|---|---|
| `nba/data/odds_api/props_2025-26.parquet` | 224 games (30 game days): points, rebounds, assists, PRA alt ladders. Columns: date, event, home, away, book, market, alt, cat, name, side (Over/Under), line, price (American), snap (time of the snapshot) |
| `nba/data/odds_api/props_2024-25.parquet` | 79 games (12 game days), same markets and columns |
| `nfl/data/odds_api/props_2025.parquet` | 104 games (weeks 3-15, odd): pass / rush / receiving yards, receptions, pass TDs (alt ladders), anytime TD; same columns + week |
| `nfl/data/odds_api/props_lines_open.parquet` | Tuesday spreads, every 2021-25 week: season, week, home, away, book, home_line, price |

`python -m nbasim.props_bt` sims every priced game from what was known before it and
grades every line (calibration, the blend fit, whether value overs pay, the parlay picker
replayed on real prices); it writes `blend.json`.

## Columns

| Column | Meaning |
|---|---|
| Score | 0-100 blend of the hit-rate columns (small samples count less), the matchup rank and projection vs. line |
| Team / Pos / Exp | current team, position, years in the NBA (R = rookie) |
| Prop | `o`/`u` + line + category. `ALT` = alternate line, `MODEL` = no book line (see *All Players*) |
| L10 Avg / L5 Avg | average over the last 10 / 5 games (green = clears the line) |
| Projection | recency-weighted average adjusted for the opponent's defense vs. the position; the small number is projection minus line |
| Odds | best price for the chosen side. Click for every book's line and odds |
| Streak | consecutive most-recent games hitting the chosen side |
| Matchup | opponent and their rank (1-30) for the stat allowed to the player's position. 30 = allows the most; green = favorable for the chosen side |
| 2025-26 / 2026-27 | hit rate over that whole season |
| H2H | hit rate vs. this opponent across both seasons |
| L5 / L10 / L20 | hit rate over the last 5 / 10 / 20 games played |

Click a row to see the last 20 games as a bar chart against the line, and to type a
custom line (all the hit rates recalculate). **All Players** adds every rostered player
in the selected games for categories with no book line, using their recent average
rounded to x.5. **Export** saves the current filtered view as CSV.

Every raw player-game is also written to `data/gamelogs.csv`.

## Where the data comes from

- **Stats:** `nba_api` (stats.nba.com): rosters via `PlayerIndex`, every player-game via
  `LeagueGameLog`, schedule via `ScheduleLeagueV2`. A handful of requests total.
- **Backup:** if nba_api fails, `nba/update.py` switches to Basketball-Reference, scraped with
  pydoll: each `/teams/XXX/2027.html` roster, then every player's
  `/players/x/id/gamelog/YYYY/` page. Basketball-Reference bans clients doing more than
  20 requests a minute, so this is paced at one page every 3.5s: the first run takes about
  an hour, and later runs about 35 minutes (past seasons are cached; rosters and the current
  season are re-fetched once a day). If a run is interrupted, re-running resumes where it
  stopped.
- **Props/odds:** the public JSON feeds behind underdogfantasy.com and sportsbook.fanduel.com
  (no API key). FanDuel adds alternate lines and N+ milestone markets (shown with *Show Alt
  Lines*). These feeds are unofficial and can change; if one breaks the other keeps working.

## DraftKings lineups (`nba/nbadfs/`)

Save the day's DraftKings salary export (the draft page's **Export to CSV**) in the repo's
`dfs/` folder - any name; a file counts for a day when its games are on that day. Then the
usual command builds the lineups last:

```
python nba/update.py                    # board -> sims -> grade earlier slates -> today's lineups
cd nba && python -m nbadfs.run          # the lineups alone, from the board already on disk
```

Run it as close to lock as you can: the prop lines and the injury report are where tonight's
news is. A slate is sealed at its first tip-off - later runs keep the lineups that were built
before it (`--force` rebuilds). Output, in `dfs/out/`:

| File | What |
|---|---|
| `<file>_report.txt` | projections, value, leverage, the cash lineup, the tournament lineups |
| `<file>_upload_gpp.csv`, `_upload_cash.csv` | the lineups in DraftKings' upload format |
| `<file>_projections.csv` | every player: projection, minutes, range, boom/bust, ownership, optimal %, leverage |
| `<file>_lineups.csv` | the lineups, one player per row |
| `results.csv`, `results.txt` | the running record: what each lineup scored against its projection |

How it works:

- **Projections** (`project.py`): the game sims, 10,000 per game, give every player a full box
  score per sim, so DraftKings points (double-double and triple-double bonuses included) come
  out per sim and team-mates and opponents move together as they do in a real game. Each stat is
  then scaled to agree with the sportsbooks' prop lines on the board.
- **The game's line**: each game's sims are tuned until the two teams average the scores the
  spread and total imply, and a game 18+ apart entering the fourth benches the starters. Two
  seasons of results showed the sims carry only part of that - the lowest-total games ran 1.9%
  high and the highest 2.4% low; big roles on a 12+ point underdog 5.8% high and the bench in
  lopsided games ~10% low - so projections get a fitted scale for the total and the spread
  (`project.game_scale`).
- **The field** (`contest.py`): thousands of simulated opponents, each the best lineup for his
  own noisy copy of the public projections - that gives ownership. It locks knowing who plays,
  so the sims are split by whether the biggest in-doubt players suit up and each case gets its
  own field.
- **Lineups**: thousands of candidates are scored against that field in every sim. The **cash**
  lineup is the one that beats half the field most often; the **tournament** lineups are picked
  for return under a top-heavy payout, each new one favoured for winning in sims where the
  earlier ones do not (at most 4 players from a team, 3+ different players between lineups on
  slates of four or more games). Late tip-offs are seated in UTIL / G / F so a late scratch
  can be swapped.
- Left out of our lineups: players under 70% to play (`--min-play`), and players projected
  well above their season average with no prop line to back it.

`python -m nbadfs.run` options: `--lineups 10`, `--entrants 10000` and `--first 0.15` (your
contest's size and the share of the prizes that goes to 1st), `--sims`, `--min-play`,
`--allow-unconfirmed`, `--file`, `--out DIR` (trial run, leaves `dfs/out` alone), `--force`.

`nbadfs.grade` (run by `update.py` before the new slate, once a slate's games are final)
prints what each lineup scored, the best lineup that was possible, and where each score would
have finished against the field simulated that day ("beat 90% of the simulated field") - a
model of the contest, not the contest; the real answer needs a standings export (below).

Checked walk-forward, every game simmed from what was known before it and graded in
DraftKings points (players who dressed, ~28,000 player-games a season). `python -m
nbadfs.backtest` fits `nbadfs/calib.json` (read by `project.py`) on 2025-26;
`--season 2024-25 --check` scores those same settings on a season they were not fitted on:

| Average miss, DraftKings points | 2025-26 (fitted) | 2024-25 (check) |
|---|---|---|
| his season average to date | 7.95 | 7.99 |
| his last-10 average | 7.84 | 7.92 |
| the sims | 7.39 (bias -0.02) | 7.47 (bias -0.02) |
| real score inside the sims' 50% / 80% ranges | 50.2% / 80.0% | 49.5% / 79.4% |
| games where a 30+ point team-mate sat: sims / season average | 7.78 / 8.47 | 7.88 / 8.64 |
| projected 6-10 over his season average: share of that gap that showed up | 103% | 100% |
| ... 10+ over | 92% | 85% |

On the games with stored sportsbook prices, pulling the sims to the prop lines (marked down
4%: the books shade toward the over) cut the miss from 7.86 to 7.64 (223 games, 2025-26) and
from 7.85 to 7.75 (79 games, 2024-25, at full weight). Players the books leave unpriced run
about 8% under a projection of 14+, so those are scaled down. One input came out of this
work: the sims' minutes counted last season's games too heavily once a new season starts
(`params.PREV_SEASON_W`, 0.07 here; the prop sims still use 1.0) - fixing it cut the minutes
miss 17% in a player's first five games of a season and is most of why the sims beat 7.52.

What it is not: a promise. "sim return" in the report is the model grading itself and is only
good for ranking lineups; contests take ~15% off the top; and the field's ownership is modelled,
not measured - save a finished contest's standings export in `dfs/` and `nbadfs.grade` lays the
real field over ours (real ownership, the scores that cashed, where our lineups would have
finished) so that can be tuned. No late swap, Showdown or FanDuel yet.

## Settings

`nbaprops/config.py`:
- `SEASONS`: add `"2024-25"` to the front for a deeper H2H sample (adds a season column too)
- `LOOKAHEAD_DAYS`: how many days of upcoming games/props to pull
- `NAME_ALIASES`: if `nba/update.py` reports a sportsbook name it couldn't match to a roster
  player, map it here

## Files

```
update.py                  run this daily (python nba/update.py)
nbaprops/nba_source.py     nba_api fetchers
nbaprops/bbref_source.py   Basketball-Reference backup (pydoll)
nbaprops/books.py          Underdog + FanDuel lines
nbaprops/build.py          matches lines to players, defense ranks, writes the board
src/App.jsx                page state: filters, sorting, paging, export
src/lib/board.js           hit rates, streaks, projection, score
src/components/            filter bar, table, columns, expanded row, markets popover
../lol-site/public/board.json   generated data the site loads (COMMITTED, so Vercel has it)
data/                      caches + gamelogs.csv (git-ignored)
```

`npm run build` in `lol-site/` makes a static copy of the whole site in `dist/` (it includes the current
`board.json` snapshot); `npm run preview` serves that build.
