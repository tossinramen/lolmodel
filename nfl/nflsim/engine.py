"""The game engine: one NFL game, snap by snap.

Every snap reads the game state (down, distance, field position, score, clock,
timeouts), picks a play the way that team calls it in that spot, and resolves
it through the same chain real plays go through:

  pass   sack? -> scramble? -> target (who, and how deep) -> interception? ->
         catch? -> yards after catch -> fumble?
  run    ball carrier -> yards (his own carries mixed with his position's, and
         inside the 20 drawn from real runs from that exact distance) -> fumble?
  kicks  field goals by distance and kicker, punts by where they're from,
         kickoffs under the current rule, extra points and two-point tries

The clock advances by real snap-to-snap gaps for how the play ended and
whether the offence is hurrying, milking or neutral, scaled by the team's own
tempo, with the two-minute warning, timeouts, kneel-downs and the current
overtime rules on top.

Two sources of between-game variance sit above the play level, because
independent plays alone produce games far more alike than real ones:
  form   each team draws an offence and defence form for the game, nudging
         completions, sacks, interceptions and run yards together
  plan   target and carry shares are redrawn per game around their averages,
         since game plans move volume between players week to week
Both scales are set by the backtest, which checks that 80% ranges hold 80%.
"""
import math
import random
from bisect import bisect_left
from itertools import accumulate

# --- between-game variance, calibrated by the backtest
# Home field, as a form offset for the home side (and against the visitor).
# Sized so two equal teams produce the real home margin (~1.7 pts, 2024-26).
HOME_EDGE = 0.05
# Team and player effects are shrunk on recency-weighted evidence, which
# counts far fewer "plays" than really happened, so they come out too timid.
# This scales every team/player offset (and the weight on a player's own
# samples) back up; tuned by the walk-forward backtest (nflsim.backtest).
STRENGTH = 1.8
# Per-game game plan: a team's pass lean swings game to game (sd, logit). Widens
# QB attempt and RB carry ranges to what the backtest sees.
PLAN_SD = 0.30
# The starter doesn't always finish: in 6.1% of 2024-26 team-games a second QB
# threw 5+ passes (injury, benching, blowout). With this off, the backtest had
# 18.6% of real passing lines under the sim's 10th percentile instead of 10%.
QB_EXIT = 0.061
# Carry splits swing more game to game than target splits (workhorse days).
CARRY_CONC = 12.0
# Red-zone finishing: offences inside the 20 score more than the engine's
# open-field pieces imply (0.53 vs 0.59 TDs per trip, 2025-26). A form edge on
# throws there, and that chance of a second try on a run that came up short.
RZ_EDGE = 0.25
FORM_SD = 0.20            # logit-scale sd of a team's offence/defence form
PLAN_CONC = 35.0          # Dirichlet concentration of per-game usage (higher = steadier)

# --- stat columns recorded per player per game
PA, PC, PY, PT, PI, RA, RY, RT, TG, RC, RECY, RECT, ACT = range(13)
NSTAT = 13
STAT_NAMES = ["pass_att", "pass_cmp", "pass_yds", "pass_td", "pass_int",
              "rush_att", "rush_yds", "rush_td", "targets", "rec", "rec_yds", "rec_td", "active"]

QTR_ENDS = (2700, 1800, 900, 0)
# Snap-to-snap samples already carry stops at the two-minute warning and half
# ends, which the engine applies again; this restores the lost ~3% so a game
# has as many snaps as real ones (checked against 2025-26: ~60.5 per team).
CLOCK_SCALE = 1.03
CENSORED = 1000.0           # pool flag: a touchdown sample, "at least this far" (see params.cens)
ONSIDE_RECOVER = 0.10      # success rate under the current kickoff rules
# Margins (after the touchdown) where the standard chart goes for two in the 4th.
TWO_POINT_CHART = (-2, -5, -10, -13, -16, 1, 5, 12)
TWO_POINT_BASE = 0.05
TWO_MIN = (1920, 120)


def _sig(x):
    return 1.0 / (1.0 + math.exp(-x))


def _logit(p):
    p = min(max(p, 1e-4), 1 - 1e-4)
    return math.log(p / (1 - p))


def _nearest(grid, x):
    i = bisect_left(grid, x)
    if i <= 0:
        return 0
    if i >= len(grid):
        return len(grid) - 1
    return i if grid[i] - x < x - grid[i - 1] else i - 1


class Side:
    """One team's offence and defence as the engine needs them."""
    __slots__ = ("team", "qb", "qb2", "rec", "rec_pos", "tgt_w", "rush", "car_w", "p_play", "proe", "def_proe",
                 "off_sack", "def_sack", "def_cpoe", "def_int", "def_yac", "def_rush", "tempo",
                 "fourth", "sneak", "kick", "pl", "names")


def build_side(params, team, players, qb_id, posmap, names):
    t = params["teams"].get(team, {})
    S = STRENGTH
    s = Side()
    s.team = team
    s.qb = qb_id
    # the backup: the other QB with the most recent use
    others = sorted((x for x in players if len(x) > 1 and x[1] == "QB" and x[0] != qb_id),
                    key=lambda x: -(x[4] if len(x) > 4 else 0.0))
    s.qb2 = others[0][0] if others else None
    s.names = names
    players = [tuple(x) + (1.0,) * (6 - len(x)) for x in players]      # (pid, pos, tgt, car, w, p_play)
    s.p_play = {x[0]: x[5] for x in players}
    s.p_play[qb_id] = 1.0                                              # the starter is the starter
    recv = [(p, pos, tg) for p, pos, tg, ca, w, _ in players if pos in ("RB", "WR", "TE") and tg > 0]
    s.rec = [p for p, _, _ in recv]
    s.rec_pos = [pos for _, pos, _ in recv]
    s.tgt_w = [tg for _, _, tg in recv]
    carriers = [(p, ca) for p, pos, tg, ca, w, _ in players if ca > 0 and (pos != "QB" or p == qb_id)]
    s.rush = [p for p, _ in carriers]
    s.car_w = [c for _, c in carriers]
    s.proe = t.get("proe", 0.0)
    s.def_proe = t.get("def_proe", 0.0)
    s.off_sack = S * t.get("off_sack", 0.0)
    s.def_sack = S * t.get("def_sack", 0.0)
    s.def_cpoe = S * t.get("def_cpoe", 0.0)
    s.def_int = S * t.get("def_int", 0.0)
    s.def_yac = t.get("def_yac", 1.0) ** S
    s.def_rush = S * t.get("def_rush", 0.0)
    s.tempo = t.get("tempo", 1.0)
    s.fourth = t.get("fourth", 0.0)
    s.sneak = t.get("sneak", params["league"].get("sneak", 0.25))
    s.kick = params["kickers"].get(team, 0.0)
    # per-player sampling bits, with mixing weights from how much evidence each has
    K = {k: v / S for k, v in params.get("mix_k", {"air": 60, "yac": 40, "rush": 80, "scr": 60}).items()}
    pl = {}
    pools = params["pools"]
    for p in set(s.rec) | set(s.rush) | {qb_id} | ({s.qb2} if s.qb2 else set()):
        q = params["players"].get(p, {})
        pos = posmap.get(p, "WR")
        pl[p] = {
            "air": q.get("air") or pools["air_by_pos"].get(pos, pools["air_by_pos"]["WR"]),
            "air_a": q.get("air_n", 0) / (q.get("air_n", 0) + K["air"]) if q.get("air") else 0.0,
            "yac_band": pools["yac_band"].get(pos, pools["yac_band"]["WR"]),
            "yoe": S * q.get("yoe", 0.0),
            "rush": q.get("rush") or pools["run_by_pos"].get(pos, pools["run_by_pos"]["RB"]),
            "rush_a": q.get("rush_n", 0) / (q.get("rush_n", 0) + K["rush"]) if q.get("rush") else 0.0,
            "pos": pos,
            "croe": S * q.get("croe", 0.0),
            "cpoe": S * q.get("cpoe", 0.0), "int_off": S * q.get("int_off", 0.0),
            "scramble": q.get("scramble", 0.04),
            "scr": q.get("scr_yds") or pools["scramble"],
            "scr_a": q.get("scr_n", 0) / (q.get("scr_n", 0) + K["scr"]) if q.get("scr_yds") else 0.0,
        }
    s.pl = pl
    return s


class Game:
    """Everything fixed for one matchup; `run` simulates it once."""

    def __init__(self, params, home, away, playoff=False, neutral=False):
        self.p = params
        self.sides = (home, away)
        self.playoff = playoff
        g = params["grids"]
        self.playcall = g["playcall"]
        self.fourth = g["fourth"]
        self.comp = g["completion"]
        ax = params["axes"]
        self.TOGO, self.YL, self.SCORE, self.TIME = ax["TOGO"], ax["YL"], ax["SCORE"], ax["TIME"]
        self.int_curve = params["int_curve"]
        self.lg_sack = _logit(params["league"]["sack"])
        self.sack_dd = params["league"].get("sack_dd") or [0.0] * 16
        self.scr_dd = params["league"].get("scr_dd") or [0.0] * 16
        self.sack_rz = params["league"].get("sack_rz", 0.0)
        self.int_dd = params["league"].get("int_dd") or [0.0] * 16
        self.int_rz = params["league"].get("int_rz", 0.0)
        self.sneak_adj = params["league"].get("sneak_adj", {"early1": -1.2, "two": -1.0})
        self._togo, self._down = 10, 1
        self._srt = {}        # sorted views of yardage pools, for censored draws
        self.fourth_pass = params["league"].get("fourth_pass") or [0.5] * 11
        k = params["kick"]
        self.fg_curve, self.xp, self.two = k["fg_curve"], k["xp"], k["two"]
        self.sp = params["special"]
        self.pools = params["pools"]
        self.clock = params["clock"]
        self.short_sticks = params["league"].get("short_sticks", 0.0)
        self.t_pen = params["pools"].get("t_pen", 3.0)
        players = sorted({p for s in (home, away) for p in list(s.rec) + list(s.rush) + [s.qb, s.qb2] if p})
        self.players = players
        self.pidx = {p: i for i, p in enumerate(players)}
        self.diag = None      # set to a dict to count what happens, for validation
        self.home_edge = 0.0 if neutral else HOME_EDGE
        self.adj = [0.0, 0.0]    # per-game offence shifts that anchor the sims to the market (run.anchor)
        self.rec = None       # set to a dict to record scoring plays and drives (one game)
        self._act = None      # what ended the last possession / scored, for the recorder
        self._who = None      # (kind, scorer, passer) on an offensive touchdown
        self._ko_time = 0.0
        self._dd = "1_3"      # down & distance bucket of the current snap
        self._ddi = 3         # the same bucket as an index (down-1)*4 + to-go band

    # ------------------------------------------------------------ helpers
    def _draw(self, R, own, alpha, pool, dist=None):
        if alpha > 0 and R.random() < alpha:
            pool = own
        x = pool[int(R.random() * len(pool))]
        return x if dist is None else self._unc(R, pool, x, dist)

    def _unc(self, R, pool, x, dist):
        """Resolve a censored sample (a touchdown that only says "at least v
        yards") against `dist` yards of field: if v covers it, that's a score;
        otherwise draw again from the part of the pool at or beyond v."""
        n = 0
        while x >= CENSORED:
            v = x - CENSORED
            if v >= dist or n > 25:
                return float(max(v, dist) if v >= dist else v)
            srt = self._srt.get(id(pool))
            if srt is None:
                vals = sorted(pool, key=lambda z: z - CENSORED if z >= CENSORED else z)
                keys = [z - CENSORED if z >= CENSORED else z for z in vals]
                srt = self._srt[id(pool)] = (keys, vals)
            keys, vals = srt
            i = bisect_left(keys, v)
            x = vals[i + int(R.random() * (len(vals) - i))]
            n += 1
        return x

    def _plan(self, R, weights, conc=None):
        """Per-game usage: a Dirichlet draw around the average shares."""
        if not weights:
            return []
        tot = sum(weights)
        c = PLAN_CONC if conc is None else conc
        draws = [R.gammavariate(max(w / tot * c, 0.05), 1.0) if w > 0 else 0.0 for w in weights]
        return list(accumulate(draws))

    def _pick(self, R, items, cum):
        x = R.random() * cum[-1]
        return items[bisect_left(cum, x)]

    def _elapsed(self, R, sit, stop, tempo):
        pool = self.clock[f"{sit}_{1 if stop else 0}"]
        dt = pool[int(R.random() * len(pool))]
        if not stop and sit == "neutral":
            dt *= tempo
        return max(dt * CLOCK_SCALE, 1.0)

    # ------------------------------------------------------------ one game
    def run(self, R):
        P = self.p
        sides = self.sides
        stats = [0] * (len(self.players) * NSTAT)
        pidx = self.pidx

        # game-level draws
        form_off = [R.gauss(0, FORM_SD) + self.adj[0], R.gauss(0, FORM_SD) + self.adj[1]]
        form_def = [R.gauss(0, FORM_SD), R.gauss(0, FORM_SD)]
        plan = [R.gauss(0, PLAN_SD), R.gauss(0, PLAN_SD)]
        starters = [s.qb for s in sides]
        exit_at = [R.random() * 3600.0 if (s.qb2 and R.random() < QB_EXIT) else None for s in sides]
        # who is in uniform this time: each uncertain player plays with his p_play
        sits = set()
        for s in sides:
            for pid, pp in s.p_play.items():
                if pp < 1.0 and R.random() >= pp:
                    sits.add(pid)
        # mark who played: a prop on a player who sits is void, so his own
        # numbers are read only from the sims he played in (run.active_rows)
        for pid, i in pidx.items():
            if pid not in sits:
                stats[i * NSTAT + ACT] = 1
        tgt_cum = [None, None]
        car_cum = []
        for s in sides:
            cw = [0.0 if p in sits else c for p, c in zip(s.rush, s.car_w)]
            car_cum.append(self._plan(R, cw if any(cw) else s.car_w, CARRY_CONC))
        tgt_items = []
        for i, s in enumerate(sides):
            # defences that funnel targets to a position
            d = P["teams"].get(sides[1 - i].team, {}).get("def_tgt", {})
            w = [0.0 if p in sits else x * d.get(pos, 1.0) for p, x, pos in zip(s.rec, s.tgt_w, s.rec_pos)]
            if not any(w):
                w = [x * d.get(pos, 1.0) for x, pos in zip(s.tgt_w, s.rec_pos)]
            tot = sum(w) or 1.0
            draws = [R.gammavariate(max(x / tot * PLAN_CONC, 0.05), 1.0) if x > 0 else 0.0 for x in w]
            tgt_cum[i] = list(accumulate(draws))
            tgt_items.append(s.rec)

        score = [0, 0]
        timeouts = [3, 3]
        gsr = 3600.0
        first_recv = 0 if R.random() < 0.5 else 1
        poss = first_recv
        yl = self._kickoff_start(R)
        down, togo = 1, 10
        half2_started = False
        clock_running = False
        two_min_done = [False, False]
        ot = False
        ot_done = 0          # completed OT possessions
        last_poss = poss
        drive_poss, drive_rz, drive_snaps = None, False, 0
        plays = 0
        rs = None
        if self.rec is not None:
            self.rec.clear()
            self.rec.update(scores=[], drives=[])
            rs = {"score": [0, 0], "drive": None}
        self._act = None

        while True:
            plays += 1
            if rs is not None and self._act is not None:
                self._rec_tick(rs, score, gsr, ot)
            if plays > 400:
                break
            # Current OT rules: each team gets a possession, then sudden death.
            if ot and poss != last_poss:
                ot_done += 1
                if ot_done >= 2 and score[0] != score[1]:
                    break
            last_poss = poss
            if self._ko_time:
                if not (ot is False and not half2_started and gsr <= 1800):
                    gsr = self._advance(gsr, self._ko_time, two_min_done)
                self._ko_time = 0.0
            # Invariants: the ball is on the field, and you never need more than
            # the distance to the goal line (goal to go).
            yl = min(max(int(yl), 1), 99)
            togo = max(1, min(int(togo), yl))
            if self.diag is not None:
                Dg = self.diag
                if poss != drive_poss:
                    drive_poss, drive_rz, drive_snaps = poss, False, 0
                if yl <= 20 and not drive_rz:
                    Dg["rz_trips"] = Dg.get("rz_trips", 0) + 1
                    eb = "1-5" if yl <= 5 else "6-10" if yl <= 10 else "11-15" if yl <= 15 else "16-20"
                    Dg["rz_entry_" + eb] = Dg.get("rz_entry_" + eb, 0) + 1
                    self._rz_eb = eb
                    drive_rz = True
                self._drive_rz = drive_rz
            off, de = sides[poss], sides[1 - poss]
            if exit_at[poss] is not None and off.qb == starters[poss] and (ot or gsr <= exit_at[poss]):
                off.qb = off.qb2          # the starter is out; the backup finishes the game
            sd = score[poss] - score[1 - poss]

            # --- halftime / end of regulation
            if not ot and not half2_started and gsr <= 1800:
                if rs is not None:
                    self._act = "half"
                    self._rec_tick(rs, score, gsr, ot)
                if self.diag is not None and drive_rz:
                    self.diag["rz_end_clock"] = self.diag.get("rz_end_clock", 0) + 1
                    self.diag["rz_end_clock_h1"] = self.diag.get("rz_end_clock_h1", 0) + 1
                gsr = 1800.0
                half2_started = True
                timeouts = [3, 3]
                poss = 1 - first_recv
                yl, down, togo = self._kickoff_start(R), 1, 10
                clock_running = False
                continue
            if gsr <= 0:
                if self.diag is not None and drive_rz:
                    self.diag["rz_end_clock"] = self.diag.get("rz_end_clock", 0) + 1
                if not ot and score[0] == score[1]:
                    ot = True
                    gsr = 900.0 if self.playoff else 600.0
                    timeouts = [2, 2]
                    poss = 0 if R.random() < 0.5 else 1
                    last_poss = poss
                    yl, down, togo = self._kickoff_start(R), 1, 10
                    clock_running = False
                    continue
                if ot and self.playoff and score[0] == score[1]:
                    gsr = 900.0
                    continue
                break

            half_left = gsr - 1800 if gsr > 1800 else gsr
            late = (gsr <= 300) or (1800 < gsr <= 1920)
            sit = "hurry" if ((sd < 0 and gsr <= 300) or (1800 < gsr <= 1920)) else (
                "milk" if (sd > 0 and gsr <= 360) else "neutral")

            # --- kneel out the clock when leading
            if sd > 0 and gsr <= 1800 and down <= 4:
                downs_left = 5 - down
                need = 0.0
                tos = timeouts[1 - poss]
                for _ in range(downs_left):
                    if tos > 0:
                        need += 2
                        tos -= 1
                    else:
                        need += 40
                if gsr <= need and sd > 0:
                    if timeouts[1 - poss] > 0:
                        timeouts[1 - poss] -= 1
                        dt = 2.0
                    else:
                        dt = 40.0
                    gsr = self._advance(gsr, dt, two_min_done)
                    yl = min(yl + 1, 99)
                    down += 1
                    togo += 1
                    if down > 4:
                        self._act = "downs"
                        poss, yl, down, togo = 1 - poss, 100 - yl, 1, 10
                    continue
            # end of the first half deep in your own end: kneel it out
            if 1800 < gsr <= 1830 and yl >= 60 and sd >= -3:
                gsr = 1800.0
                continue

            # --- end of half / game: kick a field goal if it helps and is in range
            if half_left <= 8 and yl <= 38 and (gsr > 1800 or -3 <= sd <= 0 or (sd > 0)):
                if not (gsr <= 1800 and sd < -3):
                    res = self._field_goal(R, off, yl)
                    gsr = self._advance(gsr, 5.0, two_min_done)
                    self._act, self._fgd = ("fg" if res else "fg_miss"), yl + 17
                    if res:
                        score[poss] += 3
                        poss, yl, down, togo = 1 - poss, self._kickoff_start(R), 1, 10
                    else:
                        poss, yl, down, togo = 1 - poss, 100 - max(yl + 7, 20), 1, 10
                    clock_running = False
                    continue

            # --- choose the play
            D = self.diag
            if D is not None:
                D["snaps"] = D.get("snaps", 0) + 1
                if down == 4:
                    D["fourth"] = D.get("fourth", 0) + 1
            if down == 4:
                kind = self._fourth(R, off, yl, togo, sd, gsr)
            else:
                pp = self.playcall[down - 1, _nearest(self.TOGO, min(togo, 20)), _nearest(self.YL, yl),
                                   _nearest(self.SCORE, max(-24, min(24, sd))), _nearest(self.TIME, gsr)]
                pp = _sig(_logit(float(pp)) + off.proe + 0.5 * de.def_proe + plan[poss])
                kind = "pass" if R.random() < pp else "run"

            # --- special teams
            if D is not None and kind in ("punt", "fg"):
                D["k_" + kind] = D.get("k_" + kind, 0) + 1
                if drive_rz:
                    D["rz_end_" + kind] = D.get("rz_end_" + kind, 0) + 1
            if kind == "punt":
                gsr = self._advance(gsr, self.clock["t_punt"], two_min_done)
                b = min(int(yl // 5) * 5, 95)
                pool = self.sp["punt_pool"].get(b) or self.sp["punt_pool"][50]
                self._act = "punt"
                if R.random() < self.sp["punt_block"]:
                    self._act = "punt_block"
                    poss, yl, down, togo = 1 - poss, max(1, 100 - yl - 5), 1, 10
                elif R.random() < self.sp["punt_return_td"]:
                    self._act = "punt_ret_td"
                    score[1 - poss] += 6
                    score[1 - poss] += self._pat(R, de, score, 1 - poss, gsr)
                    yl, down, togo = self._kickoff_start(R), 1, 10
                else:
                    poss, yl, down, togo = 1 - poss, int(pool[int(R.random() * len(pool))]), 1, 10
                clock_running = False
                continue
            if kind == "fg":
                gsr = self._advance(gsr, self.clock["t_fg"], two_min_done)
                made = self._field_goal(R, off, yl)
                self._act, self._fgd = ("fg" if made else "fg_miss"), yl + 17
                if made:
                    if D is not None:
                        D["fg_made"] = D.get("fg_made", 0) + 1
                    score[poss] += 3
                    poss, yl, down, togo = 1 - poss, self._kickoff_start(R), 1, 10
                else:
                    poss, yl, down, togo = 1 - poss, 100 - max(yl + 7, 20), 1, 10
                clock_running = False
                continue

            # --- penalties
            r = R.random()
            pools = self.pools
            if r < pools["pen_off_rate"]:
                yds = pools["pen_off"][int(R.random() * len(pools["pen_off"]))]
                yds = min(yds, (100 - yl) / 2) if yl + yds >= 99 else yds
                yl = min(99, yl + int(yds))
                togo += int(yds)
                gsr = self._advance(gsr, self.t_pen, two_min_done)
                continue
            if r < pools["pen_off_rate"] + pools["pen_def_rate"]:
                yds, fd, spot = pools["pen_def"][int(R.random() * len(pools["pen_def"]))]
                if yds >= yl:
                    yds = yl - 1 if spot else min(int(yds), max(1, yl // 2))
                yds = max(int(yds), 0)
                yl = max(1, yl - yds)
                togo -= yds
                if fd or togo <= 0:
                    down, togo = 1, min(10, yl)
                gsr = self._advance(gsr, self.t_pen, two_min_done)
                continue

            # --- the snap
            if D is not None:
                if drive_snaps == 0:          # a drive counts once it has a real snap
                    D["drives"] = D.get("drives", 0) + 1
                    D["drive_start_sum"] = D.get("drive_start_sum", 0) + yl
                drive_snaps += 1
                D["k_" + kind] = D.get("k_" + kind, 0) + 1
                if down == 3:
                    D["third"] = D.get("third", 0) + 1
                if yl <= 20:
                    D["rz_" + kind] = D.get("rz_" + kind, 0) + 1
            if rs is not None:
                if rs["drive"] is None:
                    rs["drive"] = {"team": poss, "start": yl, "cur": yl, "gsr": gsr, "ot": ot, "plays": 0}
                rs["drive"]["plays"] += 1
            fo = form_off[poss] - form_def[1 - poss] + (self.home_edge if poss == 0 else -self.home_edge)
            if yl <= 20:
                fo += RZ_EDGE
            if kind == "pass":
                tb = 0 if togo <= 2 else 1 if togo <= 5 else 2 if togo <= 9 else 3
                self._dd = f"{min(down, 4)}_{tb}"
                self._ddi = (min(down, 4) - 1) * 4 + tb
                res = self._pass(R, off, de, yl, fo, poss, stats, pidx, tgt_cum, tgt_items)
            else:
                self._togo, self._down = togo, down
                res = self._run(R, off, de, yl, fo, poss, stats, pidx, car_cum)
            gained, td, turnover, stop, safety, kind_out = res
            if rs is not None and not turnover:
                rs["drive"]["cur"] = yl - gained
            # Recorded gains rarely land exactly on the marker (spots are in inches):
            # about 60% of them end a yard either side. Which side is not
            # identifiable from the counts, so split evenly.
            if gained == togo and not td and not turnover and togo + 1 < yl and R.random() < self.short_sticks:
                gained += -1 if R.random() < 0.5 else 1
            if D is not None:
                D["o_" + kind_out] = D.get("o_" + kind_out, 0) + 1
                if turnover and drive_rz:
                    D["rz_end_to"] = D.get("rz_end_to", 0) + 1
                if down == 4 and drive_rz and not td and gained < togo:
                    D["rz_end_downs"] = D.get("rz_end_downs", 0) + 1
                if turnover:
                    D["to_" + ("int" if kind_out == "int" else "fum")] = D.get("to_" + ("int" if kind_out == "int" else "fum"), 0) + 1
                if gained >= 20:
                    D["big20"] = D.get("big20", 0) + 1
                if down == 4:
                    D["fourth_go"] = D.get("fourth_go", 0) + 1
                    D["fourth_conv"] = D.get("fourth_conv", 0) + bool(td or (gained >= togo and not turnover))
                if td:
                    D[("td_pass" if kind == "pass" else "td_run") + ("_rz" if yl <= 20 else "")] = \
                        D.get(("td_pass" if kind == "pass" else "td_run") + ("_rz" if yl <= 20 else ""), 0) + 1
                if down == 3 and (gained >= togo or td):
                    D["third_conv"] = D.get("third_conv", 0) + 1
                if kind == "pass" and kind_out in ("comp", "td", "inc", "int", "fum"):
                    D["att_yards"] = D.get("att_yards", 0) + gained

            if late and not stop and R.random() < self.clock["oob_late_rate"]:
                stop = True
            # defence trailing late burns timeouts to stop a running clock
            if not stop and sd > 0 and gsr <= 150 and gsr > 0 and timeouts[1 - poss] > 0:
                timeouts[1 - poss] -= 1
                stop = True
            # offence trailing late does the same
            if not stop and sd < 0 and gsr <= 60 and timeouts[poss] > 0:
                timeouts[poss] -= 1
                stop = True
            dt = self._elapsed(R, sit, stop, off.tempo)
            # Two-minute drill: an offence that wants points (any time before the
            # half, or tied/trailing late) calls timeout, or spikes it, rather than
            # let the clock die with a field goal in range.
            if not stop and not safety and not turnover and not td:
                left = gsr - 1800 if gsr > 1800 else gsr
                wants = (gsr > 1800) or sd <= 0
                if wants and left <= 120:
                    if timeouts[poss] > 0 and (yl - gained) <= 60:
                        timeouts[poss] -= 1
                        dt = self._elapsed(R, sit, True, off.tempo)
                    elif left - dt < 4 and (yl - gained) <= 40:
                        dt = max(0.0, left - 4)       # hurry up and spike
                        if down <= 2:
                            down += 1
            gsr = self._advance(gsr, dt, two_min_done)

            if safety:
                self._act = "safety"
                score[1 - poss] += 2
                if ot:
                    break
                # the team scored on free-kicks from its 20; the scorers start near their 42
                poss, yl, down, togo = 1 - poss, 58, 1, 10
                continue
            if turnover:
                self._act = "pick6" if turnover == "pick6" else ("int" if kind_out == "int" else "fum")
                if turnover == "pick6":
                    score[1 - poss] += 6
                    score[1 - poss] += self._pat(R, de, score, 1 - poss, gsr)
                    if ot:
                        break       # a defensive score ends overtime
                    yl, down, togo = self._kickoff_start(R), 1, 10   # scoring team kicks to us
                else:
                    poss, yl, down, togo = 1 - poss, max(1, min(99, 100 - (yl - gained))), 1, 10
                continue
            if td:
                if self.diag is not None and drive_rz:
                    self.diag["rz_td"] = self.diag.get("rz_td", 0) + 1
                    self.diag["rz_td_" + self._rz_eb] = self.diag.get("rz_td_" + self._rz_eb, 0) + 1
                self._act = "td"
                score[poss] += 6
                score[poss] += self._pat(R, off, score, poss, gsr)
                kicker = poss
                poss, yl, down, togo = 1 - poss, self._kickoff_start(R), 1, 10
                # trailing late, the scoring team tries an onside kick
                if gsr <= 150 and 0 < score[poss] - score[kicker] <= 16:
                    if R.random() < ONSIDE_RECOVER:
                        poss, yl = kicker, 55
                    else:
                        yl = 45
                continue
            yl -= gained
            togo -= gained
            if togo <= 0:
                down, togo = 1, min(10, yl)
            else:
                down += 1
                if down > 4:
                    self._act = "downs"
                    poss, yl, down, togo = 1 - poss, 100 - yl, 1, 10

        if rs is not None:
            if self._act is None:
                self._act = "end"
            self._rec_tick(rs, score, gsr, ot)
        if self.diag is not None:
            D = self.diag
            D["games"] = D.get("games", 0) + 1
            D["ot"] = D.get("ot", 0) + (1 if ot else 0)
            D["tie"] = D.get("tie", 0) + (1 if score[0] == score[1] else 0)
        for s_, q_ in zip(sides, starters):
            s_.qb = q_
        return score, stats

    # ------------------------------------------------------------ recorder
    RESULT = {"td": "Touchdown", "fg": "Field goal", "fg_miss": "Missed FG", "punt": "Punt",
              "punt_block": "Blocked punt", "punt_ret_td": "Punt, returned for TD", "int": "Interception",
              "fum": "Fumble", "pick6": "Interception, returned for TD", "downs": "Downs",
              "safety": "Safety", "half": "End of half", "end": "End of game"}

    @staticmethod
    def _qclock(gsr, ot):
        if ot:
            q, left = 5, gsr
        else:
            q = 1 if gsr > 2700 else 2 if gsr > 1800 else 3 if gsr > 900 else 4
            left = gsr - (4 - q) * 900
        left = max(int(round(left)), 0)
        return q, f"{left // 60}:{left % 60:02d}"

    def _rec_tick(self, rs, score, gsr, ot):
        """Write down what the last possession-ending event did: any points
        (with the scorer), and close the drive it ended."""
        act, rec = self._act, self.rec
        self._act = None
        q, clock = self._qclock(gsr, ot)
        teams = (self.sides[0].team, self.sides[1].team)
        names = {**self.sides[0].names, **self.sides[1].names}
        nm = lambda pid: names.get(pid, "?")
        for t in (0, 1):
            pts = score[t] - rs["score"][t]
            if pts <= 0:
                continue
            if act == "td" and self._who:
                kind, a, b, yds = self._who
                text = f"{nm(a)} {yds}-yd pass from {nm(b)}" if kind == "pass" else f"{nm(a)} {yds}-yd run"
            elif act == "fg":
                text = f"{self._fgd}-yd field goal"
            else:
                text = {"pick6": "Interception returned for TD", "punt_ret_td": "Punt returned for TD",
                        "safety": "Safety"}.get(act, "Score")
            if pts >= 6:
                text += {7: " (kick)", 8: " (2-pt conversion)", 6: " (try failed)"}.get(pts, "")
            rec["scores"].append({"q": q, "clock": clock, "team": teams[t], "pts": pts, "text": text,
                                  "home": score[0], "away": score[1]})
        rs["score"] = list(score)
        d = rs["drive"]
        if d is not None:
            sq, sclock = self._qclock(d["gsr"], d["ot"])
            st = d["start"]
            own, opp = teams[d["team"]], teams[1 - d["team"]]
            rec["drives"].append({
                "team": own, "q": sq, "clock": sclock,
                "start": "50" if st == 50 else (f"{own} {100 - st}" if st > 50 else f"{opp} {st}"),
                "plays": d["plays"], "yards": int(d["start"] - (0 if act == "td" else d["cur"])),
                "secs": int(max(d["gsr"] - gsr, 0)) if d["ot"] == ot else None,
                "result": self.RESULT.get(act, act)})
            rs["drive"] = None
        self._who = None

    # ------------------------------------------------------------ pieces
    def _advance(self, gsr, dt, two_min_done):
        new = gsr - dt
        for i, mark in enumerate(TWO_MIN):
            if not two_min_done[i] and gsr > mark >= new:
                two_min_done[i] = True
                return float(mark)
        for q in QTR_ENDS:
            if gsr > q >= new and q in (1800, 0):
                return float(q)
        return new

    def _kickoff_start(self, R):
        # the kickoff itself runs clock; charged here since every kickoff passes through
        self._ko_time = self.clock["t_kick"]
        if R.random() < self.sp["kick_return_td"]:
            return 1
        pool = self.sp["kick_start"]
        return int(pool[int(R.random() * len(pool))])

    def _fourth(self, R, off, yl, togo, sd, gsr):
        p = self.fourth[_nearest(self.TOGO, min(togo, 20)), _nearest(self.YL, yl),
                        _nearest(self.SCORE, max(-24, min(24, sd))), _nearest(self.TIME, gsr)]
        go, fg, punt = float(p[0]), float(p[1]), float(p[2])
        go = _sig(_logit(go) + off.fourth)
        if yl > 45:
            fg = 0.0
        if yl < 30:
            punt = 0.0
        # trailing late, there is nothing to kick for
        if gsr <= 120 and sd < -3:
            punt, fg = 0.0, 0.0
        tot = go + fg + punt or 1.0
        x = R.random() * tot
        if x < go:
            # 4th-down tries are their own call: past 1 to go it is nearly all passes
            pp = self.fourth_pass[min(togo, len(self.fourth_pass) - 1)]
            return "pass" if R.random() < _sig(_logit(pp) + off.proe) else "run"
        return "fg" if x < go + fg else "punt"

    def _field_goal(self, R, off, yl):
        dist = int(min(max(yl + 17, 18), 70))
        p = _sig(_logit(self.fg_curve[dist - 18]) + off.kick)
        return R.random() < p

    def _pat(self, R, side, score, poss, gsr):
        diff = score[poss] - score[1 - poss]          # after the six, before the try
        go_two = gsr <= 900 and diff in TWO_POINT_CHART
        if go_two or R.random() < TWO_POINT_BASE:
            return 2 if R.random() < self.two else 0
        return 1 if R.random() < self.xp else 0

    def _pass(self, R, off, de, yl, fo, poss, stats, pidx, tgt_cum, tgt_items):
        qb = off.qb
        q = off.pl.get(qb)
        pools = self.pools
        qi = pidx.get(qb, None)
        # sack
        k = self._ddi
        if R.random() < _sig(self.lg_sack + self.sack_dd[k] + (self.sack_rz if yl <= 20 else 0.0)
                             + off.off_sack + de.def_sack - 0.5 * fo):
            yds = int(pools["sack"][int(R.random() * len(pools["sack"]))])
            if yl - yds >= 100:
                return 0, False, None, False, True, "sack"
            if R.random() < pools["fum_sack"]:
                return yds, False, "fumble", True, False, "sack"
            return yds, False, None, False, False, "sack"
        # scramble
        if q and R.random() < _sig(_logit(max(q["scramble"], 1e-4)) + self.scr_dd[k]):
            yds = int(self._draw(R, q["scr"], q["scr_a"], pools["scramble"], yl))
            if qi is not None:
                stats[qi * NSTAT + RA] += 1
            if yds >= yl:
                if qi is not None:
                    stats[qi * NSTAT + RY] += yl
                    stats[qi * NSTAT + RT] += 1
                self._who = ("run", qb, None, yl)
                return yl, True, None, True, False, "scramble"
            if qi is not None:
                stats[qi * NSTAT + RY] += yds
            return yds, False, None, False, False, "scramble"
        if qi is not None:
            stats[qi * NSTAT + PA] += 1
        # throwaway / no intended receiver
        if not tgt_items[poss] or R.random() < pools["no_target"]:
            return 0, False, None, True, False, "inc"
        rid = self._pick(R, tgt_items[poss], tgt_cum[poss])
        r = off.pl[rid]
        ri = pidx[rid]
        stats[ri * NSTAT + TG] += 1
        if yl <= 20:
            pool = pools["rz_air"][(int(yl), self._ddi >= 8)]
            air = int(pool[int(R.random() * len(pool))])
        else:
            air = self._draw(R, r["air"], r["air_a"], pools["air_by_pos"].get(r["pos"], pools["air_by_pos"]["WR"]))
            air = int(round(air + pools["air_shift"].get(r["pos"], {}).get(self._dd, 0.0)))
        air = max(-8, min(air, yl + 9, 60))
        a_i = min(max(air, -5), 60) + 5
        D = self.diag
        if D is not None:
            D["tgt"] = D.get("tgt", 0) + 1
            D["air_sum"] = D.get("air_sum", 0) + air
        # interception
        p_int = self.int_curve[a_i]
        if R.random() < _sig(_logit(p_int) + self.int_dd[self._ddi] + (self.int_rz if yl <= 20 else 0.0)
                             + q["int_off"] + de.def_int - 0.5 * fo):
            if qi is not None:
                stats[qi * NSTAT + PI] += 1
            if R.random() < pools["int_return_td"]:
                return air, False, "pick6", True, False, "int"
            return max(air, 0), False, "int", True, False, "int"
        pc = float(self.comp[a_i, int(min(max(yl, 1), 99)) - 1, self._ddi]) / max(1.0 - p_int, 0.5)
        if R.random() >= _sig(_logit(min(pc, 0.995)) + q["cpoe"] + r["croe"] + de.def_cpoe + fo):
            return 0, False, None, True, False, "inc"
        # caught
        rem = yl - air
        if rem <= 0:
            yac = 0                       # caught in the end zone
        elif rem <= 20:
            pool = pools["rz_yac"][int(rem)]
            yac = int(rem + pool[int(R.random() * len(pool))])
        else:
            band = 0 if air <= 0 else 1 if air <= 4 else 2 if air <= 9 else 3 if air <= 19 else 4
            pool = r["yac_band"][band]
            yac = self._unc(R, pool, pool[int(R.random() * len(pool))], rem) + r["yoe"]
            yac = int(round(yac * de.def_yac)) if yac > 0 else int(round(yac))
        yds = air + yac
        if D is not None:
            D["catch"] = D.get("catch", 0) + 1
            D["yac_sum"] = D.get("yac_sum", 0) + yac
        stats[ri * NSTAT + RC] += 1
        if qi is not None:
            stats[qi * NSTAT + PC] += 1
        if yds >= yl:
            stats[ri * NSTAT + RECY] += yl
            stats[ri * NSTAT + RECT] += 1
            if qi is not None:
                stats[qi * NSTAT + PY] += yl
                stats[qi * NSTAT + PT] += 1
            self._who = ("pass", rid, qb, yl)
            return yl, True, None, True, False, "td"
        stats[ri * NSTAT + RECY] += yds
        if qi is not None:
            stats[qi * NSTAT + PY] += yds
        if R.random() < pools["fum_rec"]:
            return yds, False, "fumble", True, False, "fum"
        return yds, False, None, False, False, "comp"

    def _run(self, R, off, de, yl, fo, poss, stats, pidx, car_cum):
        pools = self.pools
        if not off.rush:
            return 0, False, None, False, False, "run"
        togo = self._togo
        sneak = False
        if togo <= 2 and off.qb in pidx:
            p = _sig(_logit(min(max(off.sneak, 0.01), 0.95))
                     + (self.sneak_adj["two"] if togo == 2 else
                        self.sneak_adj["early1"] if self._down <= 2 else 0.0))
            sneak = R.random() < p
        rid = off.qb if sneak else self._pick(R, off.rush, car_cum[poss])
        if rid != off.qb and off.pl[rid]["pos"] == "QB":
            rid = off.qb                 # QB keepers go to whoever is at QB now
        r = off.pl[rid]
        ri = pidx[rid]
        stats[ri * NSTAT + RA] += 1
        if sneak:
            pool = pools["sneak"]
            yds = int(self._unc(R, pool, pool[int(R.random() * len(pool))], yl))
        elif togo <= 2 and yl > 20:
            pool = pools["short_run"][(togo, self._down >= 3)]
            yds = int(round(self._unc(R, pool, pool[int(R.random() * len(pool))], yl) + de.def_rush + 2.0 * fo))
        elif yl <= 20:
            pool = pools["rz_run"][int(yl)]
            yds = int(pool[int(R.random() * len(pool))])
            if yds < yl and R.random() < RZ_EDGE:
                yds = max(yds, int(pool[int(R.random() * len(pool))]))
        else:
            yds = self._draw(R, r["rush"], r["rush_a"],
                             pools["run_by_pos"].get(r["pos"], pools["run_by_pos"]["RB"]), yl)
            yds = int(round(yds + de.def_rush + 2.0 * fo))
        if yl - yds >= 100:
            stats[ri * NSTAT + RY] += yds
            return 0, False, None, False, True, "safety"
        if yds >= yl:
            stats[ri * NSTAT + RY] += yl
            stats[ri * NSTAT + RT] += 1
            self._who = ("run", rid, None, yl)
            return yl, True, None, True, False, "td"
        stats[ri * NSTAT + RY] += yds
        if R.random() < pools["fum_run"]:
            return yds, False, "fumble", True, False, "fum"
        return yds, False, None, False, False, "run"
