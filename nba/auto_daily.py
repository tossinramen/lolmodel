"""Daily NBA update without anyone at the keyboard: run update.py, then commit and push ONLY the NBA site files.

Run by Windows Task Scheduler (task "lolmodel NBA daily") every 15 minutes from 9 AM; it waits until about
2.5 hours before the day's first tip-off (ESPN schedule), runs once, and is quiet the rest of the day. bet-tracker on the droplet then posts the Top 20 an hour before the first tip and watches injuries.

    python nba/auto_daily.py            # what the task runs (skips if today already succeeded)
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


LEAD = timedelta(hours=2, minutes=30)     # update ~5 min + Vercel ~2 min + bot posts 60 min before tip, with slack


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
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    if state.get(today) in ("pushed", "manual", "no games") and not args.force:
        if state[today] != "no games":
            capture_late_prices()
        return 0
    first = None
    if not args.force:
        # run about LEAD before the day's first tip-off (bet-tracker posts 60 min before it)
        first = first_tip(today)
        if first is None:
            log(f"{today}: no NBA games - nothing to do")
            state[today] = "no games"
            STATE.write_text(json.dumps(dict(sorted(state.items())[-30:]), indent=1), encoding="utf-8")
            return 0
        start_at = first - LEAD
        if now < start_at:
            if state.get(f"wait:{today}") != start_at.isoformat():
                log(f"{today}: first tip {first:%I:%M %p} ET - update will run at {start_at:%I:%M %p} ET")
                state[f"wait:{today}"] = start_at.isoformat()
                STATE.write_text(json.dumps(dict(sorted(state.items())[-60:]), indent=1), encoding="utf-8")
            return 0

    log(f"--- {today}: running nba/update.py")
    t0 = time.time()
    out = DATA / f"update_{today}.log"
    # the task starts this with pythonw (no window), but the sim steps fail under pythonw (no console), so the
    # update itself runs with the regular python.exe next to it, with its console window hidden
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
        log("No main prices for today's games. The next scheduled run will retry.")
        return 1

    # pick up commits made on GitHub (e.g. the LoL patch bot) before adding ours; fast-forward only touches
    # the files those commits change, so uncommitted work elsewhere in the repo is untouched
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
        state[today] = "committed"
    else:
        p = git("push", "origin", "HEAD:main", check=False)
        if p.returncode:
            log(f"push failed: {(p.stderr or p.stdout).strip()[:300]}")
            return 1
        log("pushed - Vercel will redeploy; bet-tracker posts the Top 5 + tracker an hour before the first tip")
        state[today] = "pushed"
    STATE.write_text(json.dumps(dict(sorted(state.items())[-30:]), indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"FAILED: {e}")
        sys.exit(1)
