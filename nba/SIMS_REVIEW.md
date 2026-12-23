# NBA player-prop sims: how they work, how they've done, what to improve

## Website pick cards

Top Picks opens on **v2 Top 20**, the highest total units in the 38-slate sportsbook replay. It retains the sections for picks 1–5, 6–10 and 11–20. **v3 Top 2** is a separate daily list of the first two v3 singles, the highest-ROI singles card in the replay. Each list uses its own saved prices and results. The history view also exposes the earlier recorded cards.

Both cards are logged by the normal pre-tip simulation run and freeze at the first tip. The forward report compares the cards on the same graded dates. The late-price report accepts either card's label.

```powershell
python -m nbasim.toppicks_replay --forward
python -m nbasim.prop_prices --card "v2 Top 20"
python -m nbasim.prop_prices --card "v3 Top 2"
```

## December 8 follow-up

The daily prop card now takes up to ten positive-EV singles using the v3 ranking. It keeps the top 20 ranked candidates in the sealed log for forward comparison. A DNP voids at its original rank, an exact tie pushes, and the ledger uses box-score settlement. The source book is stored with the price. Book-specific injury settlements need verified injury data and are outside this ledger.

The recorded Top 20 cards returned **+25.89u in October, −7.30u in November, and −1.31u through December 7** at 1u per pick. Eight of the ten October cards were reconstructed from saved pre-tip snapshots. This audit used the original ranks and box-score settlement, and excludes dates already marked invalid.

| Strategy | Slates | Picks | Profit | ROI | Slate-to-slate max drawdown |
|---|---:|---:|---:|---:|---:|
| v3 top 20 | 38 | 760 | +38.37u | +5.0% | 18.5u |
| v3 top 10 | 38 | 380 | +35.59u | +9.4% | 10.8u |
| v3 positive EV, up to 10 | 38 | 376 | +37.61u | +10.0% | 8.7u |
| v3 above 2% EV, up to 10 | 38 | 308 | +30.97u | +10.1% | 10.6u |

The positive-EV card returned +15.85u in October, +19.05u in November and +2.71u in December. The 38-slate replay uses the same-day board committed before first tip with usable props and final box scores. Both the v3 rules and fixed blend used dates in this replay. These figures describe historical behavior and give no forward estimate of profitability.

On the 28 slates after a ten-slate calibration warmup, the two-leg alt-over replay used one book, different games, and 2.00–2.20 estimated decimal odds. Expanding calibration earned +1.53u and 21-day calibration lost 2.95u at one parlay per slate. A 2% EV hurdle found only three and five parlays respectively, both with losses. The code multiplies the archived leg prices. Actual parlay quotes were unavailable. The market-only and refit singles models also underperformed v3 on this slice.

Downweighting minutes from before a long layoff to 0.07 reduced the all-player minutes MAE from 5.25 to 5.14 in 2024–25, from 5.27 to 5.12 in 2025–26, and from 5.26 to 4.86 this season. In games two through six after the layoff, this season's MAE fell from 5.66 to 4.80. The current-season odds replay uses the original saved sims, so its profit figures do not measure this minutes change. Historical rate priors and rotation histories now use games before the simulation date.

Two separate samples totaling 88 games compared fixed and variable player rates with the new minutes weighting. Each matchup used 350 simulations per version. Mean-one lognormal multipliers on usage, rebounds and assists widened the nominal 80% intervals. Main-line Brier score improved from 0.25538 to 0.25396 in the first sample and was effectively flat in the second at 0.25711 versus 0.25713. The daily model keeps fixed player rates pending a larger test.

The scheduled job retries when today's main prices are missing. After the daily update, it attempts a fresh price capture within 35 minutes of each game's scheduled tip and records the scrape time. The CLV report matches the same book, player, side and line, and requires the quote to have been captured after selection. These snapshots approximate closing prices. The report includes match coverage and capture lead time.

Run these from `nba/` with the cached box scores and the usual seal password in the environment if configured.

```powershell
python -m nbasim.toppicks_replay
python -m nbasim.toppicks_replay --forward
python -m nbasim.prop_prices
```

## Probability and matchup tests

The raw 70–75% band averaged **72.0% predicted and 53.9% realized** on 824 unique two-sided main lines, including lines outside the published card. Points were 60.4%, rebounds 55.8%, assists 55.0%, and the points-containing combos 50.9–51.3%. The sample excludes DNPs and whole-number lines. Each book's quote for the same player, stat, game and line counts toward a single outcome.

The separate walk-forward test evaluated 17,116 settled lines on 28 slates after a ten-slate warmup. Each probability fit excluded same-day and later results. Per-stat calibration improved the raw sim Brier score from **0.25507 to 0.24958**. The no-vig market scored **0.24858**. Lower Brier scores mean better probability estimates on this sample. On the 534 test lines in the raw 70–75% band, the raw sims predicted 71.9%, calibration predicted 55.5%, the market implied 52.3%, and 52.8% hit. The calibration-only and raw-sim betting replays returned similar profit on the broader candidate pool at +13.95u and +13.99u, respectively, over 280 picks each.

| Probability model | Brier score | Top 10 units | November | December |
|---|---:|---:|---:|---:|
| Market + sim fit | 0.24868 | −6.35u | +3.66u | −10.00u |
| Add L5 minutes and per-minute production | 0.24889 | −12.56u | −5.28u | −7.28u |
| Add schedule-adjusted opponent defense | 0.24873 | +9.45u | +5.79u | +3.65u |
| Add shrunk player-vs-team history | 0.24873 | −2.17u | +6.97u | −9.13u |
| Add shot type and zone matchup | 0.24874 | −13.73u | −2.63u | −11.10u |
| Add all four | 0.24905 | −11.76u | −3.44u | −8.32u |

These betting comparisons use the same broader candidate pool and up to ten positive-EV singles per slate at 1u each. The published v3 card uses a different candidate pool and a separate, previously fitted blend. The opponent feature compares actual production against the other players' own prior per-minute rates and pools observations by expected minutes. It increased replay returns in both months and had a slightly worse probability score than the experiment's baseline. The sample is too short to establish a betting edge.

Removing the current v3 hard head-to-head filter returned +34.58u versus +37.61u with it over the same 376 picks per strategy. The version without the filter earned +4.04u more in November and +5.34u less in December. Both comparisons reuse dates that informed the rules.

The shot mismatch test used 336 cached ESPN games. It matched each player's prior shot mix to the opponent's prior make percentage allowed in court zones and groups such as pull-ups and floaters. The local feed supplies shot descriptions and coordinates. Individual defender assignments would require tracking data. The daily ranking still uses the existing features.

```powershell
python -m nbasim.prop_tuning
```

## Two-pick replay and card tuning

The first two recorded picks from October 21 through December 7 both hit on 16 of 40 fully graded slates. Sixteen split and eight lost both legs. One additional slate had a DNP. Excluding reconstructed October cards, both picks hit on 12 of 32 fully graded slates. The longest sweep streak in the recorded sequence was four slates. December had one sweep in seven slates. Seven recorded pairs came from the same team. Among the 33 fully graded different-team pairs, both hit on 15.

This replay uses pre-tip FanDuel and DraftKings lines. It applies a hypothetical fixed 3× gross payout to fully graded pairs, with a +2u win and −1u loss at 1u per slate. Ties and DNPs are tallied separately. Actual PrizePicks projections, eligibility and payouts were unavailable in the archives.

Across all 38 usable replay slates, taking the first two positive-EV v3 picks from different teams hit both 18 times, split 15 times and lost both five times. The fixed 3× result was +16u. Selecting by the highest raw sim confidence on near-even lines and from separate games hit both 11 times and returned −5u. The v3 rules and weights used part of this archive.

| Pick rule over the same 28 later slates | Both hit | Hypothetical 3× profit |
|---|---:|---:|
| Current v3 EV rank, two teams | 13/28 | +11u |
| v3 plus opponent, two teams | 13/28 | +11u |
| Raw confidence, near-even book lines and two games | 6/28 | −10u |
| Calibrated confidence, near-even book lines and two games | 10/28 | +2u |

For the singles test, every variant used the same v3 filters and the same cap of ten positive-EV picks. The opponent and teammate terms were fit to earlier dates only. The v3 baseline was already fit on part of the archive. The teammate feature used the archived injury report, then compared earlier production when the highest-usage listed absence had played and sat for the same team.

| Singles variant | Picks | Total | November | December |
|---|---:|---:|---:|---:|
| Current v3 | 276 | +22.52u | +19.81u | +2.71u |
| Add opponent adjustment | 268 | +24.54u | +22.11u | +2.43u |
| Add teammate absence | 278 | +2.92u | +5.91u | −2.99u |
| Add both | 274 | +9.47u | +8.02u | +1.45u |
| Feed the calibrated sim into the v3 blend | 18 | −2.82u | −3.18u | +0.36u |

The opponent adjustment earned 2.02u more across the test and slightly less in December. It tied the existing two-pick rule in both-hit count. The daily ranking keeps the current v3 model.

```powershell
python -m nbasim.pair_replay
```

## Same-budget comparison

These results rerank the same 38 archived slates at their saved prices. The fixed slate stake divides 1u equally among the strategy's picks each day. ROI uses 1u per pick. These figures measure pick rules using the saved simulations.

| Singles strategy | Picks | Units at 1u per pick | ROI | Units at 1u total per slate |
|---|---:|---:|---:|---:|
| v2 Top 20 | 760 | +52.04u | +6.8% | +2.60u |
| v2 Top 5 | 190 | +28.11u | +14.8% | +5.62u |
| v3 Top 2 | 76 | +15.49u | +20.4% | +7.75u |
| v3 Top 5 | 190 | +24.93u | +13.1% | +4.99u |
| v3 positive EV, up to 10 | 376 | +37.61u | +10.0% | +3.81u |
| v3 Top 20 | 760 | +38.37u | +5.0% | +1.92u |

The v3 Top 2 lost 2.77u at 1u per pick over December 2–7. The two-team 3× replay hit two of six slates in that stretch and broke even. Across genuinely posted cards since October, excluding backfills and invalid slates, the Top 2 earned +0.73u and the full Top 20 earned −0.13u. All archives are retrospective, and the v3 rules and weights used some of these dates.

## Original season review

*Snapshot as of 2026-12-08. The code lives in `nba/nbasim/`. Every number below comes from this season's (2026-27) logged picks or from walk-forward replays over git snapshots of `lol-site/public/nba_sims.json` and `board.json`.*

The goal is a daily list of 20 NBA player props ("Top Picks"; ranks 1–5 are posted to Discord as "Locks") that beats FanDuel and DraftKings prices. This doc covers:
1. how a pick is produced, end to end;
2. the results so far;
3. what we know is wrong;
4. ranked improvement ideas.

---

## 1. Pipeline, end to end

Up to three times on game days, at **2 AM, noon and first tip − 90 min** (`nba/auto_daily.py` → `nba/update.py`):

1. **Board** (`nba/nbaprops/`): today's slate, rosters, the injury report and Rotowire's *expected lineups* (starters, plus a play % for listed players).
   - Every FanDuel/DraftKings prop line is scraped: the main line plus alternate ladders.
   - Player game logs come from the season's box scores.
   - All of it is written to `lol-site/public/board.json`.
2. **Sims** (`python -m nbasim.run`): 5,000 simulated games per matchup, written to `lol-site/public/nba_sims.json`.
3. **Top Picks** (`nbasim/top20.py`): turns the sims plus prices into the ranked list, logged in `lol-site/public/nba_top20.json`. The list is locked at the first tip-off.
4. **Grading**: from the box scores the next day. One special rule: if a player exits before the 2nd half, a pick that would have lost becomes a push; a win stays a win.

### 1a. Player inputs (`nbasim/params.py`, `PlayerBook.rates`)
For each player, as of the game date (earlier games only):

| Input | How it's computed |
|---|---|
| Window | His last **60 games at most**, **crossing into last season** |
| Rate weights | Exponential decay with a **15-game half-life** (`GAME_HL`): the game 15 back counts ½, 30 back ¼ |
| Thin samples | Blended with league-average per-minute rates until he has about 15 games (`PRIOR_MIN = 120`, `PRIOR_FADE = 15`) |
| Shooting % | 2P / 3P / FT shrunk toward league (0.535 / 0.360 / 0.780) with 80 / 120 / 40 attempts of prior |
| Per-minute rates | Usage (FGA + TOV + FT trips per minute), turnover share, FT-trip share, 3PA share, OREB, DREB, AST, STL, BLK |
| **Minutes projection** | Weighted mean of recent minutes, **8-game half-life** (`MIN_HL`). Anything above 18 is pulled toward 18 (`18 + 0.92·(m − 18)`), because a backtest showed recent minutes overstate big roles |
| Minutes spread | The weighted SD of his own minutes (capped at 9), combined with 16% of the projection |
| Last-season minutes | Weighted **the same as this season's** (`PREV_SEASON_W = 1.0`). The DFS solver uses 0.07, which a backtest showed cuts the minutes error 17% in a player's first 5 games back from a layoff |

**Team inputs** (`team_inputs`, 60-day half-life): pace (the average of both teams), offensive-rebound rate (own offence + opponent's defence − league) and an assist-rate multiplier.

**There are no opponent-defence inputs at the player level.** The opponent affects a player only through:
- pace;
- the OREB% matchup;
- the team-level market anchoring in §1d.

So it doesn't model things like "this team allows a lot of rebounds to centres" or "this team allows assists".

### 1b. Who plays (`nbasim/run.py`, `build_slate`)
- **Injury status → chance he plays:** Out 0, Doubtful 0.15, Questionable/GTD 0.5. This is combined (minimum) with Rotowire's play %.
- **Rotation chance** (coach's decision): Rotowire starters get 1.0. Others get the share of the team's last 5 games they played in (at least 0.1). With fewer than 3 games of history it falls back to a minutes-based guess.
- **Fill-in starters:** a starter whose usual role is under 26 min gets `0.30 × usual + 19.7` minutes (fitted on 2,000+ starts) and a wider minutes SD (≥ 8).

### 1c. The game engine (`nbasim/engine.py`)
Each of the 5,000 sims does the following.

**Minutes**
- Each player is drawn from Normal(projection, SD), clipped to 0–44.
- A player with a play chance below 1 may sit entirely.
- There's a 2% chance he leaves early (injury or fouls) and keeps 10–60% of his minutes.
- Only the top 11 play. Starters keep their minutes; the bench is squeezed or stretched so the team totals 240.

**Pace**: possessions are drawn from Normal(average pace, 4). Each side also gets a per-game shooting "form" multiplier, Normal(1, 0.025).

**Each possession**
1. A player on the floor uses it, chosen with weight minutes share × usage rate.
2. The outcome is a turnover (60% are steals, credited by steal rate), a FT trip or a shot. A shot is a 3 with his 3PA share, and makes with his FG% × form × the anchor multiplier.
3. A made shot is assisted with p = 0.538 for a 2 or 0.848 for a 3, times the team's assist multiplier. The assister is chosen from his teammates by assist rate.
4. A miss: 20% of missed 2s are blocked. The rebound goes offensive with the OREB% matchup (the possession continues) or defensive. Rebounders are chosen by OREB/DREB rate × floor time; 10% go to team rebounds.

**Blowouts**: if the margin is 18+ entering the 4th, the top-5 minutes players drop to 45% of their floor time for the rest of the game.

**Overtime**: a tie after 48 minutes goes to overtime.

The constants were matched to 2025-26 team box totals (`python -m nbasim.backtest`).

### 1d. Market anchoring (`nbasim/sim.py`, `anchor`)
Before the main run, 300 sims × 3 iterations nudge each offence's make-probability multiplier until the average score matches the market:
- home = (total + spread) / 2;
- away = total − home.

**This fixes team scoring only.** Individual players' points, rebounds and assists keep whatever share the rates give them. It also does nothing for rebounds or assists beyond the knock-on from more or fewer misses and makes.

### 1e. From sims to a probability
- **Sim chance** = the share of the 5,000 sims where the stat clears the line.
- **Board colour chance** (`nbasim/blend.json`, fit in `props_bt.py` on 2025-26 Odds API history): a per-book, per-stat logistic blend of the recalibrated sims and the no-vig price.
- **Top Picks blend** (`nbasim/toppicks_blend.json`):

  `logit(p) = 0.2814·logit(sim) + 0.9085·logit(no-vig price) − 0.0545`

  This was **fit on 2026-10-21 → 2026-12-01** (19,604 props: the sims' side, main lines, pts/reb/ast/combos). The fitted weights alone tell the story: the market price carries about three times the weight of the sims.

### 1f. Top Picks selection (`nbasim/top20.py`, `picks_for`), rules tag `toppicks-v3` (since 12/8)
Candidates:
- main lines only; stats pts, reb, ast, PTS+REB, PTS+AST, PTS+REB+AST;
- the side is whichever one the sims favour;
- players with a play chance of at least 0.9;
- prices are the best of FanDuel and DraftKings.

Then:
- **EV** = blended p × decimal odds − 1.
- One pick per player. The list holds 20 picks, plus 10 spares used if someone is ruled out.

Skips and demotions:
- An over is skipped if his head-to-head over-rate against this opponent is ≤ 35% (from board logs).
- **v3 (12/8):** REB+AST is skipped entirely. **PTS+REB+AST overs** are skipped. **Overs on players averaging under 25 min** (last 10 games) are skipped.
- An over where his team is a 10+ point underdog is flagged and sorted below everything else.

---

## 2. Results

### 2a. Live logged picks (what was actually posted, 10/21 → 12/7)
The ranking method changed mid-season (sim % → sims + rules → blend EV on 12/2).

| | Record | Units | ROI |
|---|---|---|---|
| Top 5 | 122-81-2 | +11.2u | ≈ +5% |
| Top 20 | 476-338-4 | +21.4u | ≈ +2.6% |

| Period | Top 5 | Top 20 |
|---|---|---|
| Before 12/2 | 109-64-2, +17.3u | 410-284-4, +21.6u |
| 12/2 → 12/7 (blend EV live) | 13-17, −6.2u | 66-54, −0.2u |

The months tell the same story:

| Month | Units |
|---|---|
| October | +24.5u |
| November | −1.9u |
| December | −1.3u |

The edge has faded since October.

### 2b. Trends across all 818 graded Top 20 picks (logged)

| Slice | Record / win% | Units |
|---|---|---|
| Assists | 65.2% | +21.2u |
| REB+AST | 54-54 | −11.5u |
| PTS+REB+AST unders | 62.3% | +8.5u |
| PTS+REB+AST overs | 46.9% | −4.1u |
| All unders | — | +22.7u |
| All overs | — | −1.4u |
| Overs, player averaging < 25 min | 62-63 | −13.7u (lost in both halves of the season) |
| Overs, player averaging 25+ min | 92-59 | +11.0u |
| Overs, 30–34 min players | 73.8% | +12.2u |
| Games with a market total of 228+ | — | +26u |
| **Sim chance 70–75%** | **53.4%** | **−17.7u** |

**How much the sims overshoot the line:**

| | Sim median | Line | Actual average |
|---|---|---|---|
| Overs | 10.4 | 7.8 | 8.7 |
| Unders | 9.1 | 12.0 | 11.1 |

The line is closer to the result than the sims are. Part of this is selection bias, since we pick where the sims disagree most with the line.

**Minutes in the game itself decide most picks:**
- overs went 27.5% when the player played 5+ minutes fewer than his L10 average;
- unders went 35.2% (−33.6u) when he played 5+ more.

His recent minutes trend did not predict this.

### 2c. Walk-forward replay: v2 (blend EV) vs v3 (blend EV + new skips)
The replay is built from the last git snapshot before each day's first tip, graded from box scores. It covers 45 of the 47 game days; 10/20 and 11/01 have no pre-tip snapshot.

| Window | | v2 | v3 |
|---|---|---|---|
| All (in-sample for the blend) | Top 5 | 123-72, +34.5u | 123-72, +31.3u |
| | Top 10 | 230-155, +40.9u | 233-152, +41.7u |
| | Top 20 | 443-322, +49.9u | 442-323, +41.8u |
| 10/21–11/14 | Top 20 | +52.4u (ROI +14.4%) | +44.8u |
| 11/15–12/07 | Top 20 | −2.6u | −3.0u |
| **12/02–12/07 (after the blend fit)** | Top 5 | 13-17, −6.1u | 16-14, −0.6u |
| | Top 10 | 31-29, −2.9u | 34-26, +1.7u |
| | Top 20 | 65-55, −2.0u | 69-51, +3.5u |

How to read this:
- **The replay before 12/2 is optimistic.** The blend weights were fit on those same days.
- **The v3 rules were found on the logged picks through 12/7.** So no row above is a clean out-of-sample test of v3. Over the whole replay, v3 is roughly a wash against v2. The rules were derived from the old sim-ranked list, and blend-EV ranking was already avoiding many of those picks.
- **Noise:** with 120 picks at about 55%, the win-rate SE is about ±4.5 points. Six days can't separate a +3% rule from a −3% one. Judging a rule needs roughly 400+ forward picks.
- **Side mix (Top 20):** v2 was 554 unders / 211 overs; v3 is 622 / 143. v3 leans heavily on unders.

### 2d. Do we have all the lines each day?
Mostly.
- The median pre-tip board has **6,171 prop rows (about 804 main lines, 89 players)**.
- **Six days had zero props in the pre-tip snapshot:** 10/26, 11/05, 11/08, 11/09, 11/17 and 11/18. On 11/13 only 18 players were priced.
  - On those days the scrape failed or ran before the books posted.
  - Some of them still got live picks from a later run, but the replay can't rebuild them.
- Opening prices and closing prices are **not stored** separately, only the price at scrape time. So we can't measure closing-line value (CLV).
- On a normal day v3 finds a median of **63 qualifying picks**, so 20 isn't a constraint. Removing the under-25-min overs doesn't leave the list short.

### 2e. Would more sims per game help?
**No.**
- At 5,000 sims, a 70% chance has a sampling error of ±0.65 points (√(0.7·0.3/5000)). 20,000 sims would make that ±0.32.
- The 70–75% band hits 53%, which is a **~19-point bias**, not noise. More sims would just estimate the same wrong number more precisely.

---

## 3. What's wrong (diagnosis)

1. **The sims are overconfident.** Each player's rates are treated as *exactly known*. The only randomness is minutes, game pace and form (±2.5%), plus possession dice. In reality:
   - his true rate is uncertain;
   - his role shifts game to game;
   - the matchup changes his usage and rebounding.

   That missing variance makes the distribution too narrow, so extreme lines look like 75% when they're closer to 55%. The fitted blend (price 0.91, sims 0.28) is the symptom.
2. **No player-level opponent effect.** Rebounds and assists depend on the opponent's rebounding and defensive style, but the engine only sees team pace and OREB%. The market prices this; we don't.
3. **Minutes projection is backward-looking only.**
   - It uses an 8-game decay, gives last season full weight, and last runs at first tip − 90 min.
   - Late scratches, lineup confirmations and minutes restrictions for later games are missed.
   - The blowout model triggers only on the simulated score, not on the expected spread.
4. **Selection amplifies the bias.** Ranking by "sims vs price disagreement" picks exactly the cases where the sims are most wrong. That's why the sim median overshoots the line on the picks.
5. **Evaluation is mostly in-sample.** Both the blend and the v3 rules were fit on the data they're judged on.
6. **The edge decayed after October.** This could be early-season stale lines, books adjusting, or regression to the mean; we can't tell yet.

---

## 4. Improvement ideas, ranked by expected value and effort

| # | Idea | Why | Effort | How to check |
|---|---|---|---|---|
| 1 | **Add rate uncertainty in the engine**: per sim, draw each player's usage, rebound and assist multipliers from a distribution whose width shrinks with sample size (e.g. lognormal, SD ≈ k/√games, plus a role-volatility term) | Fixes overconfidence at the source; widens the distributions | Medium | `nbasim.backtest`: 50%/80% range coverage per stat should hit 50/80 (it currently runs narrow); calibration curve of the sim chance |
| 2 | **Per-stat calibration of the sim chance** (isotonic or logistic by stat × side × line size), refit walk-forward weekly | Cheap fix for the 70–75% band; makes the sim term in the blend worth more | Low | Brier score / reliability by band on held-out weeks |
| 3 | **Re-run the sims about 45 min before each game's tip** (not only the first) | Catches late scratches and confirmed lineups; minutes are the biggest single driver of losses | Low–medium | Minutes MAE at run time vs actual, compared to the current run |
| 4 | **`PREV_SEASON_W = 0.07` for prop sims** (as nbadfs does) | Last year's role stops outweighing this year's early in the season | One line, plus a re-fit | `nbasim.backtest` minutes error; replay |
| 5 | **Opponent-adjusted rebound and assist rates** (opponent's DREB/OREB allowed by position, assists allowed, defensive 3PA rate) | Matchup effects the market prices and we don't | Medium | Per-stat bias by opponent quintile before and after |
| 6 | **Spread-aware blowout and minutes**: scale starters' expected minutes by the market spread | Big favourites' starters sit; big dogs' starters may too | Low | Bias of sim minutes vs actual by spread bucket |
| 7 | **Store opening and closing prices; log CLV per pick** | CLV is the fastest honest signal (it stabilises in ~100 picks vs ~1,000 for win rate) | Low (re-scrape near tip, no paid API) | Average CLV of the Top Picks; does positive CLV predict ROI? |
| 8 | **Guard against empty boards**: if props < X when the sims run, retry the scrape before locking picks | Six days lost so far | Low | Count of zero-prop days |
| 9 | **Freeze the rules and grade forward**: no new rules until about 400 forward picks; keep v2 as a shadow ranking for comparison | Stops overfitting to noise | None | Forward ROI v3 vs shadow v2 |
| 10 | **Fewer picks**: in the replay the Top 10 returned +10.6% ROI. Picks 11–20 added only about +9u over ~380 picks (≈ +2%), and −8u since 11/15 | Picks 11–20 are near zero EV | None | Tier ROI forward |
| 11 | **Paid minutes projections (e.g. Rotowire)** | Only worth it if they beat ours | Money | Compare their projected minutes vs ours vs actual on the same games before buying |

**Not recommended:**
- **More sims** (§2e).
- **More hand-picked skip rules from the same 800 picks.** Each new slice is another chance to fit noise.

---

## 5. File map

| Path | What |
|---|---|
| `nba/update.py` | Daily driver: board → sims → DFS → shots |
| `nba/auto_daily.py` | Scheduled runs at 2 AM, noon and first tip − 90 min; commits only the NBA site files |
| `nba/nbaprops/` | Board scraping: books, injuries, Rotowire lineups, logs; ESPN shots (`espn_shots.py`) |
| `nba/nbasim/params.py` | Player and team inputs (decay, shrinkage, minutes) |
| `nba/nbasim/engine.py` | Possession engine and its constants |
| `nba/nbasim/sim.py` | `build_game`, `anchor` (market), parallel `simulate` |
| `nba/nbasim/run.py` | `build_slate` (who plays), summarises the sims into `nba_sims.json` |
| `nba/nbasim/top20.py` | Top Picks rules, logging, grading |
| `nba/nbasim/toppicks_blend.json` | Top Picks sims/price blend weights |
| `nba/nbasim/blend.json`, `props_bt.py` | Board colour blend, fit on 2025-26 Odds API history |
| `nba/nbasim/backtest.py` | Walk-forward sim accuracy: range coverage, bias, team totals |
| `lol-site/public/nba_sims.json`, `board.json`, `nba_top20.json` | Outputs. The sims and Top Picks files are AES-GCM sealed; unseal with `nbasim.seal.unseal`; the password is held by the owner |

Ground rules for anyone working on this:
- **Don't commit or push**; the owner commits.
- Don't spend Odds API credits on daily boards.
- Keep the NBA site files sealed.
