# LoL model: what's wrong and what to try

## Status (2026-11-16, implemented)

Chosen on the 2025 dev year (train 2023-24), then tested once on 2026:

| Change | In production? | 2026 effect |
|---|---|---|
| Series context (game in series, series score, previous winner), inferred from the schedule | yes, in both models | draft-only 55.7% -> 58.3% |
| League tier flags + tier x (pelo, elo, form) | yes | major+intl slope 0.75 -> 0.87; LCK/LPL alone still 0.76 |
| Margin-aware Elo (K x (1950s / game length)^2, clipped 0.5-2) | yes | draft+team log loss 0.613 -> 0.607, acc 66.2% -> 66.5% |
| Draft + player-on-champion (comfort, champ_exp) as the draft model | tested, not shipped | 64.2% acc but lost money on the priced games (it tracks the market) |
| Report by tier and game in series | yes (feature_report.txt) | |

serve.py takes optional `gameNum`, `seriesScore`, `prevWinner`; LivePage sends them from lolesports game wins.

Money on Sunshine's 3,069 bets (same $ per bet): no version is reliably profitable. New draft-only with the
"bet the underpriced side" rule shows +$230k, but +$284k of that is one game (WE vs BLG game 3, 2026-06-13);
without it -$54k, and Jul-Oct it lost -$149k. Draft+team loses $250-300k under every rule. Luck alone is about
+/-$160k. Better accuracy does not turn into profit against a market price that already knows team strength.
The open lever for profit is problem 5 below: a few thousand priced games and a model of result ~ price + draft.

### Update: rolling refit and unit sizing (2026-11-16)

- Recency weights now use the game date with a 1-year half-life (was season label, 1.5y). Chosen on 2025 with
  monthly refits (0.5 / 1.0 / 1.5y tested); 2026 with monthly refits: team log loss 0.6056 -> 0.6045, small.
  The served model is refit on everything each time train_model.py runs, so retrain at least monthly.
- One bet per game Sunshine bet (711), 1u = $1,000, at his price:
  - Half-Kelly on the model's edge over the price (max 5u, skip < 2% EV) LOSES for every model (-2% to -6%):
    the models disagree with the price on almost every game, so Kelly bets big on underdogs constantly.
  - Units by the model's confidence in its own pick (50-55% 1u ... 70%+ 5u), tiers fixed in advance:
    draft-only new (monthly refit) +114u, ROI +6.0%; only on Sunshine's side when the model agrees +122u, +8.6%;
    draft+team new +60u, +2.6%; Sunshine's side 1u flat +27u, +3.8%. Luck SD about 60-75u for the model
    strategies, so about 2 SD; up in 5 of 6 months; best single game only about 10u. Several rules were tried,
    so treat it as promising, not proven. Track it forward on new games before staking real money.

Written 2026-11-16 from a diagnosis of the 2026 holdout (10,175 games, models trained on 2023-25 only)
and of 735 games where we have a Polymarket price (Sunshine's game-winner bets, May 27 - Oct 31).
No model code was changed. Analysis scripts and data are in the session scratchpad
(`lol_preds2026.py`, `sunshine_vs_model.py`, `lol_preds2026.csv`, `sunshine_vs_model.csv`).

## What the numbers say

| On the 735 priced games | Accuracy | Log loss |
|---|---|---|
| Market price (Polymarket) | 63.9% | 0.631 |
| Draft + team model | 59.3% | 0.663 |
| Draft-only model | 56.2% | 0.683 |

- The market beats both models on the games people actually bet on. In a regression of the result on
  the market price plus either model, the model's weight is about zero (team -0.02, draft +0.06).
  Neither model currently adds information the price doesn't already have.
- Draft + team is 66.3% over the whole holdout but only 59.3% on the priced games. The priced games are
  the top leagues and internationals, and that is exactly where the model is weakest (see problem 1).
- Draft-only's +$33k while copying Sunshine is inside the luck range (about +/-$160k), so it is not yet
  evidence of an edge. Its 55% win rate is what the backtest says it should be.

## Problems found, in order of how much they matter

### 1. Draft + team is overconfident in the top leagues (the main reason it loses money)

Calibration slope by league (1.0 = confidence is right, below 1 = too confident):

| League | Accuracy | Model's average confidence | Slope |
|---|---|---|---|
| LPL | 62.8% | 68.4% | 0.60 |
| LCK | 63.1% | 68.8% | 0.70 |
| LCS | 65.4% | 66.2% | 0.77 |
| CBLOL | 61.5% | 64.2% | 0.80 |
| LCK CL | 60.9% | 64.3% | 0.80 |
| LEC | 64.8% | 66.6% | 0.85 |
| Internationals (Worlds, MSI, EWC, EM, ...) | 62.8% | 64.7% | 0.89 |
| Minor leagues (LJL, TCL, NLC, LIT, HM, ...) | 68-75% | 64-68% | 1.4 - 2.2 |

One model is fit across every league, so it averages "minor leagues are predictable" with "top leagues
are close". It then overstates favourites in LPL/LCK and understates them in minor leagues. All the
betting is in the top leagues. Teams with 60+ games in the year (the top teams) have slope 0.76.

Where the draft + team bets lost: LPL -14%, LCK CL -15%, EM -20%, WSCI -23%, Asia Masters -18%,
Prime League -39% (it agreed with Sunshine on only 23% of bets there and won 32%).
When it disagreed with the market favourite it was right 40% of the time.

**Try:**
- Add league tier (major / academy / regional / international) as a feature, and interactions of tier
  with `elo_diff`, `pelo_diff`, `form_diff`. Or fit the confidence scale per tier (walk-forward).
- Check the result per league, not only overall: target slope 0.9-1.1 in LPL, LCK, LEC, LCS.
- Prime League: check team-name / roster matching ("BIG" and others) before trusting its ratings there.

### 2. No series context; accuracy collapses in later games of a series

| Game in series | Draft + team accuracy | Draft only |
|---|---|---|
| 1 | 66.5% | 55.0% |
| 2 | 68.9% | 57.5% |
| 3 | 65.1% | 54.5% |
| 4 | 59.8% | 54.7% |
| 5 | 51.4% | 56.2% |

Game 3 bets were the worst bucket for draft + team (-15.9%). Later games only happen between evenly
matched teams, the loser picks side, and under Fearless Draft the comfortable champions are already used.
The model knows none of this.

**Try:**
- Features: game number, series score so far, who won the previous game, best-of length.
- Fearless: champions already used in the series; recompute comfort/experience on what is left.
- Shrink the team-strength edge as the series goes long (a team at 1-1 or 2-2 is closer than Elo says).

### 3. Draft-only uses 6 team-level averages and leaves out draft information it could legally use

`N_DRAFT = 6`: champion win rate, synergy, counter score, patch win rate, patch presence trend,
league-patch win rate. But `champ_exp_diff` (how many games each player has on the champion they picked)
is the 2nd most important feature in the whole model and `comfort_diff` is also known at draft time.
Both are in the "team" group, so draft-only never sees them.

**Try:**
- A third variant "draft + player-on-champion" (the 6 + `champ_exp_diff` + `comfort_diff`). It is still
  only draft-time information and should be clearly above 55.7%.
- Richer draft features: lane matchup by role (not one pooled counter score), side-specific champion
  win rates (blue 53.6% overall), who has last pick / counter-pick by role, comp shape (AP/AD mix,
  frontline, engage, scaling vs early), bans taken from a player's best champions.
- Patch changes: draft-only dropped to 51.3% in Sep 2026 (new patch). Champion stats use a 60-day
  half-life; try weighting by patch (current patch first, shrink to previous patch when few games).

### 4. Team strength (Elo) is crude

- Team Elo K=24 and player Elo K=16 for every game; a 20-minute stomp counts the same as a 45-minute
  coin flip. Try margin-aware updates (gold difference at 15, game length, kills).
- Regions are only linked by a starting mean. Try a league-strength rating updated from international
  games so cross-region matches (EM, WSCI, DCGI, Asia Masters, EWC: all losing) are priced better.
- Roster changes: player Elo is the top feature, so check substitutes and mid-season swaps are picked up
  for the game being predicted (starting five known at draft).

### 5. The backtest does not measure what we bet on

- Accuracy over all leagues hides problem 1. Add to `train_model.py`'s report: accuracy, log loss and
  calibration slope by league tier and by game number.
- Add a market benchmark: price for each game, model vs price, and profit at the price. Polymarket's
  price history is free; pull the pre-draft and post-draft price for every LoL game market (not just
  the games Sunshine bet) so there are thousands of priced games instead of 735.
- The backtest fits once on 2023-25 and never refits during 2026. Use a walk-forward refit (monthly),
  which is how the served model actually behaves.

### 6. Small data issues

- 248 holdout rows have `game = 0` or dates in Jul-Dec 2025 while labelled 2026. Check the date and
  game-number parsing for those leagues.
- 22 Prime League games could not be matched to Polymarket names.

## If the goal is win rate

- Win rate and profit are different things here: Sunshine won 62% and lost money, draft-only won 56%
  and made a little, because favourites cost more.
- Confidence filter works for win rate: draft + team is right 78% when it says 70%+, and 84% when it
  says 80%+ (whole holdout). After fixing problem 1 these buckets become trustworthy in top leagues too.
- For profit, the only thing that can work is the part the price doesn't know. The draft signal is the
  candidate (it is only 0.31 correlated with the price, team signal is 0.75). The plan: train
  result ~ market price + draft features on a few thousand priced games (problem 5), and bet only when
  that says the price is off.

## Suggested order

1. Reporting by league tier and game number, plus the "draft + player-on-champion" variant (problems 3, 5). Small.
2. League-tier features / per-tier scaling (problem 1). Small, biggest effect on the bets.
3. Series context and Fearless features (problem 2). Medium.
4. Pull Polymarket price history for all LoL game markets and build the market benchmark (problem 5). Medium.
5. Margin-aware Elo and league-strength rating (problem 4). Medium.
6. Richer draft features (problem 3). Larger; judge each by walk-forward log loss, not accuracy.
