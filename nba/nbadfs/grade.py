"""Earlier slates' lineups against the real box scores (update.py runs this before the new slate).

    python -m nbadfs.grade          # every logged slate whose games are final and not graded yet
    python -m nbadfs.grade --all    # re-grade everything

For each slate: what the cash lineup and each tournament lineup actually scored next to its
projection, the best lineup that was possible, and how close the player projections were.
The running record is dfs/out/results.csv (one row per lineup) and dfs/out/results.txt.

If you save a contest's standings export from DraftKings (the CSV behind "Export Lineups"
on a finished contest) anywhere in dfs/, it is matched to its slate by the players in it and
the real field is laid over ours: real ownership next to the projected ownership, the scores
that cashed and won, and where each of our lineups would have finished.
"""
import argparse
import json
import sys
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from nbaprops import config
from nbaprops.build import norm_name
from nbasim import data

from . import optimize as O, project as PJ, slate as SL
from .run import LOG_DIR

RESULTS = SL.OUT_DIR / "results.csv"
RESULTS_TXT = SL.OUT_DIR / "results.txt"
OWN_HIST = SL.OUT_DIR / "ownership_history.csv"


FULL_GAME = 235          # a team's player-minutes once its game is over (240, give or take rounding; more with overtime)
SETTLE_HOURS = 3.5       # after the last tip-off before a slate is graded: the game logs list games still being played


def box_scores(day):
    """{pid: DraftKings points} and the teams whose games are over, for a day."""
    P = data.player_logs([data.CURRENT])
    x = P[P.GAME_DATE == day]
    pts = PJ.dk_points(x[["PTS", "REB", "AST", "STL", "BLK", "TOV", "FG3M"]].fillna(0).to_numpy(dtype=np.float32))
    mins = x.groupby("TEAM_ABBREVIATION").MIN.sum()
    return dict(zip(x.PLAYER_ID.astype(int), pts.astype(float))), set(mins[mins >= FULL_GAME].index)


def settled(log):
    """True once the slate's last game has had time to finish."""
    last = log.get("last_tip") or f"{log['date']}T22:30:00"            # logs from before last_tip was saved
    return datetime.now(config.ET).replace(tzinfo=None) >= datetime.fromisoformat(last) + timedelta(hours=SETTLE_HOURS)


def read_standings(path):
    """A DraftKings contest standings export -> (entries: Points + Lineup text, players: name, own, fpts) or None."""
    try:
        df = pd.read_csv(path, encoding="utf-8-sig", low_memory=False)
    except Exception:
        return None
    if not {"Rank", "Points", "Lineup", "Player", "%Drafted", "FPTS"} <= set(df.columns):
        return None
    pl = df[df.Player.notna()][["Player", "%Drafted", "FPTS"]].copy()
    pl["own"] = pd.to_numeric(pl["%Drafted"].astype(str).str.rstrip("%"), errors="coerce") / 100
    ent = df[df.Points.notna() & df.Lineup.notna()][["Rank", "Points", "Lineup"]]
    return ent, pl.rename(columns={"Player": "name", "FPTS": "fpts"})[["name", "own", "fpts"]]


def contest_report(log, ent, pl, act, out):
    """Our slate against a real contest's field."""
    mine = {norm_name(p["name"]): p for p in log["players"]}
    pl = pl.assign(key=pl.name.map(norm_name))
    pl = pl[pl.key.isin(mine)]
    proj_own = np.array([mine[k]["own"] for k in pl.key])
    n = len(ent)
    pts = np.sort(ent.Points.to_numpy(dtype=float))[::-1]
    out(f"  REAL CONTEST: {n:,} entries.  won with {pts[0]:.1f}   top 1% {pts[max(int(n * .01) - 1, 0)]:.1f}   "
        f"top 10% {pts[max(int(n * .1) - 1, 0)]:.1f}   top 20% {pts[max(int(n * .2) - 1, 0)]:.1f}   middle {np.median(pts):.1f}")
    for lu in log["lineups"]:
        sc = sum(act.get(p["pid"], 0.0) for p in lu["players"])
        beat = float((pts < sc).mean())
        out(f"    {lu['kind']:<4} #{lu['rank']:<2} {sc:6.1f}  would have beaten {beat:.1%} of the field")
    if len(pl) >= 20:
        out(f"  OWNERSHIP, real vs ours ({len(pl)} players): correlation {np.corrcoef(pl.own, proj_own)[0, 1]:.2f}, "
            f"average miss {np.abs(pl.own - proj_own).mean():.1%}")
        d = pl.assign(ours=proj_own, miss=pl.own.to_numpy() - proj_own).sort_values("miss")
        out("    field had far more than we expected: " + ", ".join(f"{r.name} {r.own:.0%} (we said {r.ours:.0%})" for r in d.tail(5)[::-1].itertuples()))
        out("    field had far less than we expected: " + ", ".join(f"{r.name} {r.own:.0%} (we said {r.ours:.0%})" for r in d.head(5).itertuples()))
        hist = pl.assign(date=log["date"], own_proj=proj_own, salary=[mine[k]["salary"] for k in pl.key],
                         proj=[mine[k]["proj"] for k in pl.key])[["date", "name", "salary", "proj", "fpts", "own", "own_proj"]]
        old = pd.read_csv(OWN_HIST) if OWN_HIST.exists() else pd.DataFrame()
        if len(old):
            old = old[old.date != log["date"]]
        pd.concat([old, hist], ignore_index=True).to_csv(OWN_HIST, index=False)


_PULLED = [False]


def grade(path, standings, redo, out):
    log = json.loads(path.read_text(encoding="utf-8"))
    if log.get("graded") and not redo:
        return None
    if not settled(log):
        out(f"{log['date']} ({log['file']}): games may still be on - graded on a later run.")
        return None
    act, teams = box_scores(log["date"])
    slate_teams = {p["team"] for p in log["players"]}
    if not slate_teams <= teams and not _PULLED[0]:
        _PULLED[0] = True                                  # the saved game logs may predate these games: pull once
        data.REUSE = 0
        act, teams = box_scores(log["date"])
        data.REUSE = 10 ** 9
    if not slate_teams <= teams:
        out(f"{log['date']} ({log['file']}): box scores not final yet ({len(slate_teams & teams)} of {len(slate_teams)} teams in) - graded on a later run.")
        return None
    P = log["players"]
    proj = np.array([p["proj"] for p in P])
    real = np.array([act.get(p["pid"], 0.0) for p in P])
    played = np.array([p["pid"] in act for p in P])
    ok = np.array([[s in p["slots"] for s in SL.SLOTS] for p in P])
    game = pd.Series([p["team"] for p in P]).astype("category").cat.codes.to_numpy()   # a team is enough for the 2-game rule
    best = O.Solver(ok & (real > 0)[:, None], [p["salary"] for p in P], game, max_game=8).solve(real)
    perfect = float(real[best].sum()) if best is not None else float("nan")
    out(f"\n{log['date']}  ({log['file']}, built {log.get('generated', '?')})")
    # the field simulated that day, scored on what really happened (the case that matches who played)
    fs = None
    fpath = path.with_name(path.stem + "_field.npz")
    if fpath.exists():
        z = np.load(fpath)
        code = sum(int(int(pid) in act) << b for b, pid in enumerate(z["doubt"].tolist()))
        fld = z[f"f{code}"] if f"f{code}" in z.files else z[f"f{int(z['codes'][0])}"]
        fs = np.sort(real[fld.astype(int)].sum(axis=1))
    rows = []
    for lu in log["lineups"]:
        sc = sum(act.get(p["pid"], 0.0) for p in lu["players"])
        sat = [p["name"] for p in lu["players"] if p["pid"] not in act]
        beat = None if fs is None else float(np.searchsorted(fs, sc, side="left") / len(fs))
        out(f"  {lu['kind']:<4} #{lu['rank']:<2}  projected {lu['proj']:6.1f}   scored {sc:6.1f}   ({sc - lu['proj']:+6.1f})"
            + ("" if beat is None else f"   beat {beat:.0%} of the simulated field")
            + (f"   did not play: {', '.join(sat)}" if sat else ""))
        rows.append({"date": log["date"], "file": log["file"], "kind": lu["kind"], "rank": lu["rank"], "proj": lu["proj"],
                     "actual": round(sc, 2), "salary": lu["salary"], "perfect": round(perfect, 2), "dnp": len(sat),
                     "beat_sim_field": None if beat is None else round(beat, 4)})
    if fs is not None:
        out(f"  the simulated field ({len(fs):,} opponents, a model of the contest - not the real one) scored: middle {np.median(fs):.1f}, "
            f"cash line (top 45%) {np.percentile(fs, 55):.1f}, top 10% {np.percentile(fs, 90):.1f}, top 1% {np.percentile(fs, 99):.1f}, best {fs[-1]:.1f}")
    g = [r["actual"] for r in rows if r["kind"] == "gpp"]
    m = played & (proj >= 10)
    summ = {"perfect": round(perfect, 1), "best_gpp": max(g) if g else None,
            "mae": round(float(np.abs(proj[m] - real[m]).mean()), 2), "bias": round(float((proj[m] - real[m]).mean()), 2),
            "corr": round(float(np.corrcoef(proj[m], real[m])[0, 1]), 3), "n": int(m.sum())}
    out(f"  best possible lineup {perfect:.1f}" + (f"; our best tournament lineup {max(g):.1f}" if g else "")
        + f".  Projections (players who played, 10+ projected): off by {summ['mae']:.1f} on average, bias {summ['bias']:+.1f}, "
        f"correlation {summ['corr']:.2f} ({summ['n']} players)")
    miss = sorted(zip(real - proj, [p["name"] for p in P], proj, real, played), reverse=True)
    out("  beat the projection most: " + ", ".join(f"{n} {r:.0f} (proj {p:.0f})" for _, n, p, r, _ in miss[:4])
        + "   |   fell short most: " + ", ".join(f"{n} {'sat out' if not on else f'{r:.0f}'} (proj {p:.0f})" for _, n, p, r, on in miss[-4:][::-1]))
    scored = {norm_name(p["name"]): act.get(p["pid"], 0.0) for p in P}
    for sp, (ent, pl) in standings.items():
        k = pl.name.map(norm_name)
        hit = k.isin(scored).to_numpy()
        # the same slate: its players are ours, and they scored what our box scores say
        if hit.mean() >= 0.8 and np.abs(pl.fpts.to_numpy(dtype=float)[hit] - np.array([scored[x] for x in k[hit]])).mean() < 1.0:
            contest_report(log, ent, pl, act, out)
            summ["contest"] = sp.name
    log["graded"] = summ
    path.write_text(json.dumps(log, separators=(",", ":")), encoding="utf-8")
    return rows


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="re-grade slates already graded")
    args = ap.parse_args()
    logs = sorted(LOG_DIR.glob("*.json")) if LOG_DIR.exists() else []
    todo = [f for f in logs if args.all or not json.loads(f.read_text(encoding="utf-8")).get("graded")]
    if not todo:
        return
    data.REUSE = 2 * 3600
    standings = {}
    for f in SL.DFS_DIR.rglob("*.csv"):
        if SL.OUT_DIR in f.parents:
            continue
        s = read_standings(f)
        if s is not None:
            standings[f] = s
    lines = []

    def out(s=""):
        print(s, flush=True)
        lines.append(s)
    new = []
    for f in todo:
        rows = grade(f, standings, args.all, out)
        if rows:
            new += rows
    if not new:
        return
    old = pd.read_csv(RESULTS) if RESULTS.exists() else pd.DataFrame()
    if len(old):
        done = {(r["date"], r["file"]) for r in new}
        old = old[[(d, f) not in done for d, f in zip(old.date, old.file)]]
    R = pd.concat([old, pd.DataFrame(new)], ignore_index=True).sort_values(["date", "file", "kind", "rank"])
    R.to_csv(RESULTS, index=False)
    c, g = R[R.kind == "cash"], R[R.kind == "gpp"]
    best = g.groupby(["date", "file"]).actual.max()
    out(f"\nRECORD over {R.groupby(['date', 'file']).ngroups} slates:  cash lineup averages {c.actual.mean():.1f} (projected {c.proj.mean():.1f});  "
        f"tournament lineups average {g.actual.mean():.1f} (projected {g.proj.mean():.1f}), best of the set {best.mean():.1f};  "
        f"best possible {c.perfect.mean():.1f}")
    with open(RESULTS_TXT, "a", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()
