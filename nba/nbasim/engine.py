"""Possession-by-possession NBA game engine.

Each sim of a game:
  - draws every player's minutes (around his projection; questionable players
    may sit; minutes rescaled so each side fills 240), and the game's pace;
  - plays possessions in turn. On each one a player on the floor uses it
    (chance ~ his minutes share x usage rate): a turnover (maybe a steal),
    free throws, or a 2 or 3. Misses are rebounded (offensive boards keep the
    possession alive), makes are maybe assisted. Shooters, rebounders,
    passers, stealers and blockers are chosen in proportion to their own
    rates and time on the floor;
  - late in a blowout the starters sit and the bench plays;
  - a tie after 48 minutes goes to overtime.

The result is a full box score per sim, so a player's points, rebounds,
assists, threes and the team score all come out of the same game.
"""
import json
import math
import os
import random
from bisect import bisect_left
from itertools import accumulate

# stats per player, in this order
MIN, PTS, REB, AST, STL, BLK, TOV, FGM, FGA, FG3M, FG3A, FTM, FTA, OREB, DREB, ACT = range(16)
NSTAT = 16
STAT_NAMES = ["min", "pts", "reb", "ast", "stl", "blk", "tov", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta",
              "oreb", "dreb", "active"]

MIN_SD = 0.16            # minutes spread as a share of a player's projection (on top of his own history)
PACE_SD = 4.0            # possessions per team
FORM_SD = 0.025          # per-game shooting form (multiplier sd) per side
BLOWOUT = 18             # margin entering the 4th that empties the benches
BLOWOUT_STARTER = 0.45   # starters' share of their usual floor time once it's out of hand
AST_2, AST_3 = 0.538, 0.848
P_STEAL = 0.60           # turnovers that are steals
P_BLOCK = 0.20           # missed twos that were blocked
P_AND1 = 0.022           # made shots with a free throw added
P_TEAM_REB = 0.10        # missed shots no player is credited with rebounding (team rebounds)
P_EXIT = 0.02            # a player who plays leaves early (injury, fouls, illness)...
EXIT_KEEP = (0.1, 0.6)   # ...keeping this share of his minutes
ROTATION = 11            # most players a side uses in a game (the drawn minutes' top 11 play)
# (the box-score rates above are matched to 2025-26 team totals: python -m nbasim.backtest)

# dev hook: NBASIM_ENGINE='{"P_BLOCK": 0.2}' overrides constants in every worker process
globals().update(json.loads(os.environ.get("NBASIM_ENGINE") or "{}"))


class Side:
    def __init__(self, team, players, tm):
        """players: list of dicts (pid, min, min_sd, p_play, use, p3, p_ft, p_tov, fg2, fg3, ft,
        oreb, dreb, ast, stl, blk); tm: team dict (pace, oreb_pct, mult)."""
        self.team = team
        self.players = players
        self.tm = tm


class Game:
    def __init__(self, home, away, neutral=False):
        self.sides = (home, away)
        self.players = [p["pid"] for s in self.sides for p in s.players]
        self.pidx = {p: i for i, p in enumerate(self.players)}
        self.adj = [1.0, 1.0]        # offence make-probability multipliers (market anchoring)
        self.neutral = neutral

    def _minutes(self, R, side):
        """Each player's minutes this game: drawn around his projection (a
        questionable player may sit), the 11 biggest roles play, starters keep
        theirs and the bench is stretched or squeezed to fill 240."""
        P = side.players
        out = []
        for p in P:
            if p["p_play"] < 1.0 and R.random() >= p["p_play"]:
                out.append(0.0)
                continue
            sd = math.hypot(p["min_sd"], MIN_SD * p["min"])
            m = min(max(R.gauss(p["min"], sd), 0.0), 44.0) if p["min"] > 0 else 0.0
            if m > 0 and R.random() < P_EXIT:
                m *= R.uniform(*EXIT_KEEP)
            out.append(m)
        starter = [p.get("starter", False) for p in P]
        if not any(starter):                     # no lineup: the five biggest projected roles start
            for j in sorted(range(len(P)), key=lambda j: -P[j]["min"])[:5]:
                starter[j] = True
        starter = [st and out[j] > 0 for j, st in enumerate(starter)]
        # a coach plays about ten or eleven: beyond that, the smallest roles sit
        if sum(m > 0 for m in out) > ROTATION:
            order = sorted(range(len(out)), key=lambda j: (not starter[j], -out[j]))
            keep = set(order[:ROTATION])
            out = [m if j in keep else 0.0 for j, m in enumerate(out)]
        s_tot = sum(m for m, st in zip(out, starter) if st)
        b_tot = sum(m for m, st in zip(out, starter) if not st)
        if b_tot > 0 and s_tot < 240 and s_tot + b_tot > 240:
            f = (240.0 - s_tot) / b_tot              # too many minutes: the bench gives them up
            out = [m if st else m * f for m, st in zip(out, starter)]
        else:
            tot = s_tot + b_tot
            if tot > 0:
                out = [min(m * 240.0 / tot, 46.0) for m in out]
        return out

    def run(self, R):
        stats = [0] * (len(self.players) * NSTAT)
        sides = self.sides
        mins = [self._minutes(R, s) for s in sides]
        base = [p["pid"] for p in sides[0].players], [p["pid"] for p in sides[1].players]
        for si, s in enumerate(sides):
            for j, p in enumerate(s.players):
                i = self.pidx[p["pid"]] * NSTAT
                if mins[si][j] > 0:
                    stats[i + ACT] = 1
        pace = (sides[0].tm["pace"] + sides[1].tm["pace"]) / 2
        n_poss = max(int(round(R.gauss(pace, PACE_SD))), 70)
        form = [R.gauss(1.0, FORM_SD) * self.adj[0], R.gauss(1.0, FORM_SD) * self.adj[1]]
        score = [0, 0]

        def weights(si, garbage):
            ms = list(mins[si])
            if garbage:
                order = sorted(range(len(ms)), key=lambda j: -ms[j])[:5]
                for j in order:
                    ms[j] *= BLOWOUT_STARTER
                tot = sum(ms) or 1.0
                ms = [m * 240.0 / tot for m in ms]
            P = sides[si].players
            share = [m / 48.0 for m in ms]
            # a passer can't assist his own basket, so a scorer's assist weight is scaled
            # up by the share of the team's shots he doesn't take (else stars come out low)
            fg = [sh * p["use"] * max(1.0 - p["p_tov"] - p["p_ft"], 0.0) for sh, p in zip(share, P)]
            fg_tot = sum(fg) or 1.0
            return {
                "use": list(accumulate(sh * p["use"] for sh, p in zip(share, P))),
                "oreb": list(accumulate(sh * p["oreb"] for sh, p in zip(share, P))),
                "dreb": list(accumulate(sh * p["dreb"] for sh, p in zip(share, P))),
                "ast": [sh * p["ast"] / max(1.0 - f / fg_tot, 0.4) for sh, p, f in zip(share, P, fg)],
                "stl": list(accumulate(sh * p["stl"] for sh, p in zip(share, P))),
                "blk": list(accumulate(sh * p["blk"] for sh, p in zip(share, P))),
                "min": ms,
            }

        W = [weights(0, False), weights(1, False)]
        garbage = False

        def pick(cum):
            if not cum or cum[-1] <= 0:
                return None
            return bisect_left(cum, R.random() * cum[-1])

        def possession(off):
            de = 1 - off
            P, D = sides[off].players, sides[de].players
            w, wd = W[off], W[de]
            tm = sides[off].tm
            pts = 0
            for _ in range(6):                     # offensive rebounds can extend it
                j = pick(w["use"])
                if j is None:
                    return 0
                p = P[j]
                i = self.pidx[p["pid"]] * NSTAT
                x = R.random()
                if x < p["p_tov"]:
                    stats[i + TOV] += 1
                    if R.random() < P_STEAL:
                        k = pick(wd["stl"])
                        if k is not None:
                            stats[self.pidx[D[k]["pid"]] * NSTAT + STL] += 1
                    return pts
                if x < p["p_tov"] + p["p_ft"]:
                    for _ in range(2):
                        stats[i + FTA] += 1
                        if R.random() < p["ft"]:
                            stats[i + FTM] += 1
                            stats[i + PTS] += 1
                            pts += 1
                    return pts
                three = R.random() < p["p3"]
                stats[i + FGA] += 1
                if three:
                    stats[i + FG3A] += 1
                make = R.random() < (p["fg3"] if three else p["fg2"]) * form[off]
                if make:
                    v = 3 if three else 2
                    stats[i + FGM] += 1
                    stats[i + PTS] += v
                    pts += v
                    if three:
                        stats[i + FG3M] += 1
                    if R.random() < (AST_3 if three else AST_2) * tm.get("ast_mult", 1.0):
                        aw = list(w["ast"])
                        aw[j] = 0.0
                        k = pick(list(accumulate(aw)))
                        if k is not None:
                            stats[self.pidx[P[k]["pid"]] * NSTAT + AST] += 1
                    if R.random() < P_AND1:
                        stats[i + FTA] += 1
                        if R.random() < p["ft"]:
                            stats[i + FTM] += 1
                            stats[i + PTS] += 1
                            pts += 1
                    return pts
                if not three and R.random() < P_BLOCK:
                    k = pick(wd["blk"])
                    if k is not None:
                        stats[self.pidx[D[k]["pid"]] * NSTAT + BLK] += 1
                # rebound (a team rebound changes nothing but whose name goes in the box)
                credit = R.random() >= P_TEAM_REB
                if R.random() < tm["oreb_pct"]:
                    k = pick(w["oreb"]) if credit else None
                    if k is not None:
                        ii = self.pidx[P[k]["pid"]] * NSTAT
                        stats[ii + OREB] += 1
                        stats[ii + REB] += 1
                    continue
                k = pick(wd["dreb"]) if credit else None
                if k is not None:
                    ii = self.pidx[D[k]["pid"]] * NSTAT
                    stats[ii + DREB] += 1
                    stats[ii + REB] += 1
                return pts
            return pts

        q4 = int(n_poss * 0.75)
        for t in range(n_poss):
            if t == q4 and abs(score[0] - score[1]) >= BLOWOUT:
                garbage = True
                W = [weights(0, True), weights(1, True)]
            first = 0 if t % 2 == 0 else 1
            score[first] += possession(first)
            score[1 - first] += possession(1 - first)
        ot = 0
        while score[0] == score[1] and ot < 4:
            ot += 1
            for t in range(max(int(round(n_poss * 5 / 48)), 8)):
                score[t % 2] += possession(t % 2)
        # minutes played (garbage time took some from the starters)
        for si, s in enumerate(sides):
            ms = W[si]["min"] if not garbage else [0.75 * a + 0.25 * b for a, b in zip(mins[si], W[si]["min"])]
            for j, p in enumerate(s.players):
                stats[self.pidx[p["pid"]] * NSTAT + MIN] = int(round(ms[j] + (5 * ot if ms[j] > 30 else 0)))
        return score, stats
