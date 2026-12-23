"""Daily NBA update without anyone at the keyboard: run update.py, then commit and push ONLY the NBA site files.

Run by Windows Task Scheduler (task "lolmodel NBA daily") every 15 minutes from 2 AM to midnight. On game days it
updates and pushes up to three times: 2 AM, noon, and 90 minutes before the first tip-off (ESPN schedule). The early
runs are there in case the PC is off later: bet-tracker on the droplet posts whatever was pushed last, an hour before
the first tip, so the last run has to be live before then. A run missed while the PC was off happens when it is back
on; if several were missed, only the latest one runs.

    python nba/auto_daily.py            # what the task runs (skips if no run is due)
    python nba/auto_daily.py --force    # run again today anyway
    python nba/auto_daily.py --no-push  # update + commit, no push

Only these paths are ever committed, so other uncommitted work in the repo is left alone. Log:
nba/data/auto_daily.log (gitignored).
"""
import argparse
import json
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "nba" / "data"
LOG = DATA / "auto_daily.log"
STATE = DATA / "auto_daily.json"
ET = ZoneInfo("America/New_York")
PATHS = ["lol-site/public/board.json", "lol-site/public/nba_sims.json", "lol-site/public/nba_parlays.json",
         "lol-site/public/nba_top20.json", "lol-site/public/nba_past.json", "lol-site/public/nba_past",
         "lol-site/public/nba_shots.json"]
SEALED = ["lol-site/public/nba_sims.json", "lol-site/public/nba_parlays.json", "lol-site/public/nba_top20.json",
          "lol-site/public/nba_past.json"]


def log(msg):
    line = f"{datetime.now(ET):%Y-%m-%d %H:%M:%S} {msg}"
    print(line, flush=True)
    DATA.mkdir(parents=True, exist_ok=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def git(*args, check=True):
    r = subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)
    if check and r.returncode:
        raise RuntimeError(f"git {' '.join(args)} failed: {(r.stderr or r.stdout).strip()[:400]}")
    return r


LEAD = timedelta(minutes=90)          # bet-tracker posts at 60; the update takes ~5 min plus the Vercel deploy
EARLY = (("2am", 2), ("noon", 12))    # extra runs (name, hour ET)
EARLY_GAP = timedelta(hours=1)        # skip an early run this close to the pregame one
PRICE_RETRY = timedelta(hours=1)      # how long an early run waits when the books have no lines yet
KEEP_DAYS = 14


def plan(first):
    """The day's runs as [(name, time)], in order, for a first tip-off at `first`."""
    last = first - LEAD
    early = [(name, first.replace(hour=h, minute=0, second=0, microsecond=0)) for name, h in EARLY]
    return [(name, at) for name, at in early if last - at >= EARLY_GAP] + [("pregame", last)]


def due_run(runs, now, rec):
    """The latest run whose time has come, or None if it is already pushed."""
    due = [name for name, at in runs if at <= now]
    return due[-1] if due and rec.get(due[-1]) != "pushed" else None


def load_state():
    return json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}


def save_state(state, now):
    """Keep the last KEEP_DAYS days. Each day is "manual", "no games", or {run name: "pushed", ...}."""
    cutoff = (now - timedelta(days=KEEP_DAYS)).strftime("%Y-%m-%d")
    kept = {k: v for k, v in sorted(state.items()) if k[:1].isdigit() and k >= cutoff}
    STATE.write_text(json.dumps(kept, indent=1), encoding="utf-8")


def first_tip(day):
    """The day's first NBA tip-off (ET) from ESPN's scoreboard, or None if there are no games."""
    url = f"https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard?dates={day.replace('-', '')}"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    events = json.loads(urllib.request.urlopen(req, timeout=20).read()).get("events", [])
    starts = [datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(ET) for e in events]
    return min(starts) if starts else None


def all_sealed():
    files = [ROOT / p for p in SEALED] + sorted((ROOT / "lol-site/public/nba_past").glob("*.json"))
    bad = [f.name for f in files if f.exists() and not json.loads(f.read_text(encoding="utf-8")).get("sealed")]
    return bad


def capture_late_prices():
    try:
        from nbasim.prop_prices import capture
        count = capture()
        if count:
            log(f"captured late pre-tip prop prices for {count} game/book boards")
    except Exception as e:
        log(f"late prop capture failed ({type(e).__name__}): {e}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-push", action="store_true")
    args = ap.parse_args()
    now = datetime.now(ET)
    today = now.strftime("%Y-%m-%d")
    state = load_state()
    rec = state.get(today, {})
    if isinstance(rec, str):
        if not args.force:
            if rec != "no games":
                capture_late_prices()
            return 0
        rec = {}
    if rec.get("pregame") == "pushed" and not args.force:
        capture_late_prices()
        return 0
    first = first_tip(today)
    if first is None and not args.force:
        log(f"{today}: no NBA games - nothing to do")
        state[today] = "no games"
        save_state(state, now)
        return 0
    runs = plan(first) if first else []
    text = ", ".join(f"{name} {at:%I:%M %p}" for name, at in runs)
    if first and rec.get("plan") != text:
        log(f"{today}: first tip {first:%I:%M %p} ET - runs: {text}")
        rec["plan"] = text
        state[today] = rec
        save_state(state, now)
    run = due_run(runs, now, rec)
    if args.force:
        run = run or "forced"
    elif run is None:
        if "pushed" in rec.values():
            capture_late_prices()
        return 0
    elif run != "pregame" and rec.get("retry", "") > now.isoformat():
        return 0

    log(f"--- {today}: running nba/update.py ({run})")
    t0 = time.time()
    out = DATA / f"update_{today}.log"
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        exe = exe.parent / "python.exe"
    with out.open("w", encoding="utf-8") as f:
        r = subprocess.run([str(exe), str(ROOT / "nba" / "update.py")], cwd=ROOT, stdout=f,
                           stderr=subprocess.STDOUT, env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"},
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    log(f"update.py exit {r.returncode} in {time.time() - t0:.0f}s (output: {out.name})")
    if r.returncode:
        log("update failed - nothing committed")
        return 1
    bad = all_sealed()
    if bad:
        log(f"NOT committing: unsealed files {bad}")
        return 1
    board = json.loads((ROOT / PATHS[0]).read_text(encoding="utf-8"))
    if (first is not None or any(g["date"] == today for g in board["games"])) and not any(
            p["main"] and p["game"].startswith(today + "_") for p in board["props"]):
        log("No main prices for today's games. Will retry " + ("on the next check." if run == "pregame" else "in an hour."))
        rec["retry"] = (now + PRICE_RETRY).isoformat()
        state[today] = rec
        save_state(state, now)
        return 1

    git("fetch", "origin", "main")
    ff = git("merge", "--ff-only", "origin/main", check=False)
    if ff.returncode:
        log(f"could not fast-forward to origin/main: {(ff.stderr or ff.stdout).strip()[:300]}")
        return 1

    git("add", "--", *PATHS)
    if not git("diff", "--cached", "--quiet", "--", *PATHS, check=False).returncode:
        log("no NBA changes to commit")
    else:
        git("commit", "-m", f"NBA daily update {today} (auto)", "--", *PATHS)
        log("committed NBA files")
    if args.no_push:
        rec[run] = "committed"
    else:
        p = git("push", "origin", "HEAD:main", check=False)
        if p.returncode:
            log(f"push failed: {(p.stderr or p.stdout).strip()[:300]}")
            return 1
        log("pushed - Vercel will redeploy; bet-tracker posts the Top 5 + tracker an hour before the first tip")
        rec[run] = "pushed"
    state[today] = rec
    save_state(state, now)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"FAILED: {e}")
        sys.exit(1)
