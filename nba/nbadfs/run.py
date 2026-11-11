"""DraftKings NBA Classic lineups for today's slate.

    python nba/update.py              # runs this last (board -> game sims -> DFS)
    cd nba && python -m nbadfs.run    # on its own, from today's board

Save the day's DraftKings export (the "Export to CSV" button on the draft page) in dfs/.
Any file name works: a file counts for a day when the games inside it are on that day.
Written to dfs/out/:

    <file>_report.txt        everything printed here
    <file>_projections.csv   every player: projection, minutes, range, boom/bust, ownership, leverage
    <file>_lineups.csv       the cash lineup and the tournament lineups, one player per row
    <file>_upload_gpp.csv    the tournament lineups in DraftKings' upload format
    <file>_upload_cash.csv   the cash lineup in DraftKings' upload format

Columns: boom = chance of 5 x salary/1000 + 10 points (a tournament-winning night), bust = chance
he falls short of 5 x salary/1000, own = share of the simulated field on him, opt = how often he
is in the best possible lineup of a sim, lev (leverage) = opt - own.
"""
import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from nbaprops import config

from . import contest as C, optimize as O, project, slate as SL

LOG_DIR = SL.OUT_DIR / "log"
N_OPT = 2000             # sims whose best lineup is solved for the opt column


class Tee:
    def __init__(self):
        self.lines = []

    def __call__(self, s=""):
        print(s, flush=True)
        self.lines.append(s)


def lineup_rows(lu, t, own):
    return [{"slot": SL.SLOTS[k], "name": t.name[p], "team": t.team[p], "opp": t.opp[p], "salary": int(t.salary[p]),
             "proj": round(float(t.proj[p]), 1), "own": round(float(own[p]), 3), "dk_id": int(t.dk_id[p]),
             "pid": int(t.pid[p]), "name_id": t.name_id[p], "p_play": round(float(t.p_play[p]), 2)}
            for k, p in enumerate(lu)]


def show(log, title, lu, t, own, m, j, cash=False):
    sal = int(t.salary[lu].sum())
    head = f"{title}  proj {m['mean'][j]:.1f} (range {m['p10'][j]:.0f}-{m['p90'][j]:.0f})  salary ${sal:,}  owned {own[lu].sum():.0%} in total  |  "
    if cash:
        log(head + f"beats half the field in {m['cash'][j]:.0%} of sims")
    else:
        log(head + f"cash {m['cash'][j]:.0%}  top-10% {m['top10'][j]:.0%}  top-1% {m['top1'][j]:.1%}  sim return {m['ev'][j] - 1:+.0%}"
            + (f"  (~{m['dup'][j]:.0f} others on it)" if m["dup"][j] >= 1 else ""))
    for k, p in enumerate(lu):
        flag = ""
        if t.p_tag[p] < 0.97:
            flag = f"  <- on the injury report, {t.p_play[p]:.0%} to play: check before lock"
        elif t.p_play[p] < 0.97:
            flag = f"  <- sat out some recent games: {t.p_play[p]:.0%} to get in"
        log(f"    {SL.SLOTS[k]:<5}{t.name[p]:<26}{t.team[p]:>3} {'vs' if t.home[p] else '@ '} {t.opp[p]:<4}"
            f"${int(t.salary[p]):>6,}  {t.proj[p]:>5.1f}  own {own[p]:>4.0%}{flag}")


def solve(path, board, args, log):
    t0 = time.time()
    sl = SL.match(SL.read(path), board)
    day = SL.slate_date(sl)
    if not len(sl) or not SL.eligibility(sl).any(axis=0).all() or sl.game.nunique() < 2:
        log(f"DFS: {path.name} is not a Classic salary file with two or more games (Showdown is not supported) - skipped.")
        return None
    out_dir = Path(args.out) if args.out else SL.OUT_DIR
    log_path = out_dir / "log" / f"{day}_{path.stem}.json"
    now = datetime.now(config.ET).replace(tzinfo=None)
    if log_path.exists() and now >= sl.tip.min() and not args.force:
        # entries lock at the first tip-off: what was built before it is what gets graded
        made = json.loads(log_path.read_text(encoding="utf-8")).get("generated", "earlier")
        log(f"DFS: {path.name} locked at {sl.tip.min():%I:%M %p} ET - keeping the lineups built {made} "
            f"({path.stem}_report.txt). --force rebuilds them.")
        return None
    log(f"{'=' * 110}\nDRAFTKINGS NBA CLASSIC  {day}  ({path.name}: {len(sl)} players, {sl.game.nunique()} games)"
        f"   built {now:%I:%M %p} ET\n{'=' * 110}")
    miss = sl[(sl.pid < 0) & (sl.avg >= 8) & (sl.p_dk > 0)]
    if len(miss):
        log("No board player for (left out; add the spelling to NAME_ALIASES in nbaprops/config.py): "
            + ", ".join(f"{r.name} ({r.team}, {r.avg:.0f} avg)" for r in miss.itertuples()))
    started = sorted({g for g, tip in zip(sl.game, sl.tip) if tip <= now})
    if started:
        log(f"NOTE: {len(started)} of the {sl.game.nunique()} games have already tipped off - DraftKings has locked this slate.")
    table, X, info = project.run(board, sl, args.sims, args.workers, log=log)
    if table is None:
        log("None of this file's games are on the board - nothing to project.")
        return None
    t = table.reset_index(drop=True)
    n, act = len(t), info["act"]
    log(f"\nGAMES ({args.sims:,} sims each, anchored to the market)")
    for g in info["games"]:
        mk = g["market"] or {}
        line = (f"market {g['home']} {-mk['spread']:+g}, total {mk['total']:g}" if mk.get("total") is not None else "no market line")
        log(f"  {g['away']:>3} @ {g['home']:<3}  sim {g['sim_away']:.1f} - {g['sim_home']:.1f}   {line}" + ("" if g["priced"] else "   NO PROP LINES YET"))
    bare = [g for g in info["games"] if not g["priced"] or not (g["market"] or {}).get("total")]
    if bare:
        log(f"NOTE: {len(bare)} of {len(info['games'])} games have no prop lines or no spread/total yet - those projections are the sims alone. "
            "Run again nearer lock: the lines carry tonight's news.")
    ok = SL.eligibility(t)
    game = t.game.astype("category").cat.codes.to_numpy()
    team = t.team.astype("category").cat.codes.to_numpy()
    sal = t.salary.to_numpy()
    mean = t.proj.to_numpy().astype(float)
    p_play, p_tag, dk_avg = t.p_play.to_numpy(), t.p_tag.to_numpy(), t.avg.to_numpy()
    n_games = t.game.nunique()
    max_team = 5 if n_games <= 2 else 4                       # one ball: five team-mates rarely all hit
    max_shared = 7 if n_games <= 2 else 6 if n_games == 3 else 5
    rng = np.random.default_rng(int(day.replace("-", "")))

    # ---------------------------------------------------------------- the field
    # It locks knowing who plays. One field per case of the biggest in-doubt players (each
    # case's public projections are the sims of that case, so a star sitting lifts his backups).
    pool = mean > 0.5
    spec = (ok & pool[:, None], sal, game)
    cond = np.where(p_play > 0.01, mean / np.maximum(p_play, 0.01), 0.0)
    # a jump over his season average that no sportsbook line backs up: flagged wherever he is shown
    # (only where the books have priced his game: with no lines up at all there is nothing to check against)
    t["unconfirmed"] = t.priced.to_numpy() & (t.lines.to_numpy() == 0) & (mean >= 8) & (cond - dk_avg >= 6) & (cond >= 1.5 * dk_avg)
    doubt, groups = C.scenarios(act, p_tag, cond * np.minimum(p_tag, 1 - p_tag))
    V = []
    for code, idx in groups:
        m_s = X[idx].mean(axis=0).astype(float)
        V.append(C.field_values(m_s, np.where(dk_avg > 0, dk_avg * act[idx].mean(axis=0), m_s), args.field, rng))
    # ... and, in the same batch, the best possible lineup of single sims (the opt column)
    V.append(X[rng.choice(len(X), size=min(N_OPT, len(X)), replace=False)].astype(float))
    lus = O.solve_many(spec, np.vstack(V), args.workers)
    fields, own, at = [], np.zeros(n), 0
    for (code, idx), v in zip(groups, V):
        fld = O.valid(lus[at:at + len(v)], v)
        at += len(v)
        fields.append((code, idx, fld))
        own += len(idx) / len(X) * C.indicator(fld, n).mean(axis=0)
    best = O.valid(lus[at:])
    t["own"] = own
    t["opt"] = C.indicator(best, n).mean(axis=0)      # how often he is in a sim's best lineup
    t["lev"] = t.opt - t.own                          # ... against how much of the field has him

    # ---------------------------------------------------------------- our candidates
    # ours: nobody likely to sit, and nobody whose projection rests on a role no sportsbook has priced
    # (Nov 10 2026: an "expected starter" with no lines, projected 2.5x his average, was in three
    # lineups and did not play)
    mine = pool & (p_play >= args.min_play)
    if not args.allow_unconfirmed:
        mine &= ~t.unconfirmed.to_numpy()
    floor = np.percentile(X, 25, axis=0).astype(float)
    Vc = C.candidate_values(mean, floor, X, own, args.cands, rng)
    Vc[:, ~mine] = C.NEG
    cand = O.valid(O.solve_many(spec, Vc, args.workers), Vc)
    exact = np.array(O.Solver(ok & mine[:, None], sal, game).top(mean, 3), dtype=np.int32).reshape(-1, 8)
    cand = O.unique(np.vstack([exact, cand, best[mine[best].all(axis=1)]]))[0]
    cand = cand[C.team_ok(cand, team, max_team)]
    B = np.zeros((len(X), len(cand)), dtype=np.uint16)
    S = np.zeros((len(X), len(cand)), dtype=np.float16)
    dup = np.zeros(len(cand))
    for code, idx, fld in fields:
        b, s = C.evaluate(X[idx], cand, fld)
        B[idx] = np.rint(b * (args.field / max(len(fld), 1))).astype(np.uint16)
        S[idx] = s
        dup += len(idx) / len(X) * C.dupes(cand, fld, args.entrants)
    m = C.metrics(B, S, args.field, args.entrants, dup, args.first)
    tip_rank = t.tip.rank(method="dense").to_numpy()
    seat = lambda lu: O.flex_order(lu, ok, tip_rank)

    # ---------------------------------------------------------------- projections
    live = t[mean > 0].sort_values("proj", ascending=False)
    log(f"\nPROJECTIONS (top 30 of {len(live)}; all in {path.stem}_projections.csv)")
    log(f"  {'player':<26}{'tm':>3} {'pos':<6}{'salary':>7}{'proj':>6}{'pts/$k':>7}{'min':>5}{'boom':>6}{'bust':>6}{'own':>5}{'opt':>5}{'lev':>5}  note")
    for r in live.head(30).itertuples():
        note = []
        if r.p_play < 0.97:
            note.append(f"{r.p_play:.0%} to play")
        if r.lines and abs(r.mkt - 1) >= 0.06:
            note.append(f"market {r.mkt - 1:+.0%} vs sims")
        if r.unconfirmed:
            note.append("no prop line, well above his average")
        log(f"  {r.name:<26}{r.team:>3} {r.pos:<6}{r.salary:>7,}{r.proj:>6.1f}{r.value:>7.2f}{r.min:>5.0f}{r.boom:>6.0%}{r.bust:>6.0%}"
            f"{r.own:>5.0%}{r.opt:>5.0%}{r.lev * 100:>+5.0f}  " + "; ".join(note))
    fmt = lambda x: ", ".join(f"{r.name} ${r.salary:,} (opt {r.opt:.0%} vs own {r.own:.0%})" for r in x.itertuples())
    safe = live[(live.p_play >= args.min_play) & ~live.unconfirmed]
    log("\nBEST VALUE (points per $1,000): " + ", ".join(
        f"{r.name} ${r.salary:,} {r.proj:.1f} ({r.value:.2f})" for r in safe.sort_values("value", ascending=False).head(10).itertuples()))
    log("LEVERAGE (in the best lineup more often than the field has him): " + fmt(safe[safe.opt >= 0.05].sort_values("lev", ascending=False).head(8)))
    log("OVER-OWNED (the field has him more than he earns): " + fmt(live[live.own >= 0.10].sort_values("lev").head(6)))
    outs = [f"{r.name} ({r.team})" for r in t.itertuples() if r.avg >= 15 and r.p_play < 0.05]
    if outs:
        log("OUT: " + ", ".join(outs))
    shaky = [f"{r.name} ({r.team}) {r.p_tag:.0%}" for r in t.itertuples() if 0.05 <= r.p_tag < 0.95 and r.proj >= 8]
    if shaky:
        log("IN DOUBT on the injury report (chance to play): " + ", ".join(shaky))
    odd = [f"{r.name} ({r.team}) {r.proj:.0f} vs {r.avg:.0f} avg" for r in t.itertuples() if r.unconfirmed]
    if odd:
        log(f"UNCONFIRMED{'' if args.allow_unconfirmed else ', left out of our lineups'} (projected well above his season average, "
            "no prop line to back it): " + ", ".join(odd))
    if doubt:
        log("The field is simulated separately for each case of: " + ", ".join(t.name[j] for j in doubt)
            + " (" + ", ".join(f"{len(idx) / len(X):.0%}" for _, idx, _ in fields) + " of sims) - it locks knowing who plays.")

    # ---------------------------------------------------------------- lineups
    by_mean = np.argsort(-m["mean"])[:150]
    j_cash = int(by_mean[np.lexsort((m["p25"][by_mean], np.round(m["cash"][by_mean], 2)))[-1]])
    log(f"\n{'-' * 110}\nCASH LINEUP  (50/50s, double-ups, head-to-heads: the one most likely to beat half the field)\n{'-' * 110}")
    cash_lu = seat(cand[j_cash])
    show(log, "CASH", cash_lu, t, own, m, j_cash, cash=True)
    # the highest raw projection, when that is a different lineup (same players = same lineup)
    key = lambda lu: tuple(sorted(int(p) for p in lu))
    j_top = next((j for j in by_mean[:20] if len(exact) and key(cand[j]) == key(exact[0])), None)
    top_lu = None
    if j_top is not None and key(cand[j_top]) != key(cand[j_cash]):
        top_lu = seat(cand[j_top])
        log("")
        show(log, "HIGHEST PROJECTION", top_lu, t, own, m, j_top, cash=True)
    elif j_top is not None:
        log("    (this is also the highest-projected lineup)")
    port = C.portfolio(B, m["T"], 1.0 / (1.0 + dup), cand, args.lineups, max_shared=max_shared)
    log(f"\n{'-' * 110}\nTOURNAMENT LINEUPS  (#1 is the single best entry; each one after adds the most to the set)\n{'-' * 110}")
    gpp = []
    for i, j in enumerate(port, 1):
        lu = seat(cand[j])
        gpp.append((j, lu))
        show(log, f"#{i:<2}", lu, t, own, m, j)
        log("")
    if len(gpp) > 1:
        cnt = np.bincount(np.concatenate([lu for _, lu in gpp]), minlength=n)
        ex = sorted(((cnt[p], t.name[p]) for p in np.nonzero(cnt)[0]), reverse=True)
        log(f"EXPOSURE over the {len(gpp)} tournament lineups: " + ", ".join(f"{nm} {c}" for c, nm in ex))
    pay = C.gpp_payouts(args.entrants, args.first)
    log(f"\nContest: {args.entrants:,} entries, top {C.PAID:.0%} paid, 1st takes {pay[0] / pay.sum():.0%} of the prizes "
        f"(--entrants / --first to match yours). Field: {args.field:,} simulated opponents per case; {len(cand):,} candidate lineups.")
    log("'sim return' is the model grading itself (its own projections taken as the truth) - it ranks lineups, it is not a promise.")

    # ---------------------------------------------------------------- files
    log_path.parent.mkdir(parents=True, exist_ok=True)
    stem = path.stem
    keep = ["name", "team", "opp", "pos", "salary", "proj", "value", "boom", "bust", "own", "opt", "lev", "min", "p_play",
            "p10", "p25", "p50", "p75", "p90", "sd", "sim_proj", "mkt", "lines"] + project.STATS + ["avg", "status", "starter", "dk_id", "pid"]
    t[keep].sort_values("proj", ascending=False).round(3).to_csv(out_dir / f"{stem}_projections.csv", index=False)
    rows, saved = [], []
    for kind, i, j, lu in ([("cash", 1, j_cash, cash_lu)] + ([("top", 1, j_top, top_lu)] if top_lu is not None else [])
                           + [("gpp", i, j, lu) for i, (j, lu) in enumerate(gpp, 1)]):
        lr = lineup_rows(lu, t, own)
        rows += [{"kind": kind, "lineup": i, **{k: r[k] for k in ("slot", "name", "team", "opp", "salary", "proj", "own")}} for r in lr]
        saved.append({"kind": kind, "rank": i, "proj": round(float(m["mean"][j]), 2), "p10": round(float(m["p10"][j]), 1),
                      "p90": round(float(m["p90"][j]), 1), "cash": round(float(m["cash"][j]), 4),
                      "top1": round(float(m["top1"][j]), 4), "ev": round(float(m["ev"][j]), 4),
                      "salary": int(t.salary[lu].sum()), "players": lr})
    pd.DataFrame(rows).to_csv(out_dir / f"{stem}_lineups.csv", index=False)
    up = lambda lus: pd.DataFrame([[t.name_id[p] for p in lu] for lu in lus], columns=SL.SLOTS)
    up([lu for _, lu in gpp]).to_csv(out_dir / f"{stem}_upload_gpp.csv", index=False)
    up([cash_lu]).to_csv(out_dir / f"{stem}_upload_cash.csv", index=False)
    # the simulated field (rows of the log's player list), so the grader can say where a lineup's real
    # score would have finished against it - one field per case of the in-doubt players
    np.savez_compressed(log_path.with_name(log_path.stem + "_field.npz"), doubt=np.array([int(t.pid[j]) for j in doubt], dtype=np.int64),
                        codes=np.array([code for code, _, _ in fields], dtype=np.int64),
                        **{f"f{code}": fld.astype(np.int16) for code, _, fld in fields})
    log_path.write_text(json.dumps({
        "date": day, "file": path.name, "generated": datetime.now(config.ET).strftime("%Y-%m-%d %I:%M %p ET"),
        "first_tip": sl.tip.min().isoformat(), "last_tip": sl.tip.max().isoformat(),
        "sims": args.sims, "entrants": args.entrants, "lineups": saved,
        "players": [{"pid": int(r.pid), "dk_id": int(r.dk_id), "name": r.name, "team": r.team, "salary": int(r.salary),
                     "slots": list(r.slots), "proj": round(float(r.proj), 2), "own": round(float(r.own), 4),
                     "opt": round(float(r.opt), 4), "p_play": round(float(r.p_play), 3), "min": round(float(r.min), 1),
                     "avg": float(r.avg)} for r in t.itertuples()]}, separators=(",", ":")), encoding="utf-8")
    log(f"\nSaved to {'dfs/out' if not args.out else out_dir}: {stem}_report.txt, _projections.csv, _lineups.csv, _upload_gpp.csv, _upload_cash.csv   ({time.time() - t0:.0f}s)")
    (out_dir / f"{stem}_report.txt").write_text("\n".join(log.lines) + "\n", encoding="utf-8")
    return saved


def main():
    sys.stdout.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--file", help="a salary file (default: every file in dfs/ whose games are today)")
    ap.add_argument("--sims", type=int, default=10000)
    ap.add_argument("--lineups", type=int, default=10, help="tournament lineups to build")
    ap.add_argument("--entrants", type=int, default=10000, help="size of the tournament you are entering")
    ap.add_argument("--first", type=float, default=0.15, help="share of the prize pool that goes to 1st place")
    ap.add_argument("--field", type=int, default=5000, help="simulated opponents")
    ap.add_argument("--cands", type=int, default=5000, help="candidate lineups to try")
    ap.add_argument("--min-play", type=float, default=0.7, help="leave out players less likely than this to play")
    ap.add_argument("--allow-unconfirmed", action="store_true",
                    help="let our lineups use players projected well above their average with no prop line (off: they are barred)")
    ap.add_argument("--force", action="store_true", help="rebuild a slate that has already locked (replaces the lineups kept for grading)")
    ap.add_argument("--out", help="write to this folder instead of dfs/out (trial runs)")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1))
    args = ap.parse_args()
    board = json.loads(config.BOARD_JSON.read_text(encoding="utf-8"))
    today = board["meta"]["today"]
    if args.file:
        files = [Path(args.file) if os.path.exists(args.file) else SL.DFS_DIR / args.file]
    else:
        files = SL.find(today)
    if not files:
        print(f"DFS: no DraftKings salary file for {today} in dfs/ - skipped. "
              "(Export the slate's CSV from the DraftKings draft page into dfs/ and run again.)")
        return
    for f in files:
        solve(f, board, args, Tee())


if __name__ == "__main__":
    main()
