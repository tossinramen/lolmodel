"""NFL update without anyone at the keyboard: board, sims, past results, then commit and push ONLY the NFL site files.

Run by Windows Task Scheduler (task "lolmodel NFL weekly") every hour from 10 AM on Mondays and Saturdays;
the first run that succeeds pushes, and the rest of that day's runs do nothing.

    python nfl/auto_weekly.py            # what the task runs (skips if today already succeeded)
    python nfl/auto_weekly.py --force    # run again today anyway
    python nfl/auto_weekly.py --no-push  # update + commit, no push

Log: nfl/data/auto_weekly.log (gitignored).
"""
import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
NFL = ROOT / "nfl"
DATA = NFL / "data"
LOG = DATA / "auto_weekly.log"
STATE = DATA / "auto_weekly.json"
ET = ZoneInfo("America/New_York")
PATHS = ["lol-site/public/nfl_board.json", "lol-site/public/nfl_sims.json",
         "lol-site/public/nfl_parlays.json", "lol-site/public/nfl_past.json"]
STEPS = [
    ("update", [str(NFL / "update.py")], ROOT),
    ("sims", ["-m", "nflsim.run"], NFL),
    ("past", ["-m", "nflsim.past"], NFL),
]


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


def save(state):
    STATE.write_text(json.dumps(dict(sorted(state.items())[-30:]), indent=1), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-push", action="store_true")
    args = ap.parse_args()
    today = datetime.now(ET).strftime("%Y-%m-%d")
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    if state.get(today) in ("pushed", "manual") and not args.force:
        return 0

    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and (exe.parent / "python.exe").exists():
        exe = exe.parent / "python.exe"
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    for name, cmd, cwd in STEPS:
        log(f"--- {today}: {name}")
        t0 = time.time()
        out = DATA / f"auto_{name}_{today}.log"
        with out.open("w", encoding="utf-8") as f:
            r = subprocess.run([str(exe), *cmd], cwd=cwd, stdout=f, stderr=subprocess.STDOUT, env=env,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        log(f"{name} exit {r.returncode} in {time.time() - t0:.0f}s (output: {out.name})")
        if r.returncode:
            log(f"{name} failed - nothing committed; the next scheduled run will retry")
            return 1

    git("fetch", "origin", "main")
    ff = git("merge", "--ff-only", "origin/main", check=False)
    if ff.returncode:
        log(f"could not fast-forward to origin/main: {(ff.stderr or ff.stdout).strip()[:300]}")
        return 1

    git("add", "--", *PATHS)
    if not git("diff", "--cached", "--quiet", "--", *PATHS, check=False).returncode:
        log("no NFL changes to commit")
    else:
        git("commit", "-m", f"NFL update {today} (auto)", "--", *PATHS)
        log("committed NFL files")
    if args.no_push:
        state[today] = "committed"
    else:
        p = git("push", "origin", "HEAD:main", check=False)
        if p.returncode:
            log(f"push failed: {(p.stderr or p.stdout).strip()[:300]}")
            return 1
        log("pushed - Vercel will redeploy")
        state[today] = "pushed"
    save(state)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"FAILED: {e}")
        sys.exit(1)
