"""Daily NBA update without anyone at the keyboard: run update.py, then commit and push ONLY the NBA site files.

Run by Windows Task Scheduler (task "lolmodel NBA daily", 3:00 PM, and as soon as the PC is on if that time was
missed). bet-tracker on the droplet then posts the Top 20 an hour before the first tip and watches injuries.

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
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "nba" / "data"
LOG = DATA / "auto_daily.log"
STATE = DATA / "auto_daily.json"
ET = ZoneInfo("America/New_York")
PATHS = ["lol-site/public/board.json", "lol-site/public/nba_sims.json", "lol-site/public/nba_parlays.json",
         "lol-site/public/nba_top20.json", "lol-site/public/nba_past.json", "lol-site/public/nba_past"]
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


def all_sealed():
    files = [ROOT / p for p in SEALED] + sorted((ROOT / "lol-site/public/nba_past").glob("*.json"))
    bad = [f.name for f in files if f.exists() and not json.loads(f.read_text(encoding="utf-8")).get("sealed")]
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--no-push", action="store_true")
    args = ap.parse_args()
    today = datetime.now(ET).strftime("%Y-%m-%d")
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    if state.get(today) == "pushed" and not args.force:
        log(f"{today} already done - skipping")
        return 0

    log(f"--- {today}: running nba/update.py")
    t0 = time.time()
    out = DATA / f"update_{today}.log"
    with out.open("w", encoding="utf-8") as f:
        r = subprocess.run([sys.executable, str(ROOT / "nba" / "update.py")], cwd=ROOT, stdout=f,
                           stderr=subprocess.STDOUT, env={**__import__("os").environ, "PYTHONIOENCODING": "utf-8"})
    log(f"update.py exit {r.returncode} in {time.time() - t0:.0f}s (output: {out.name})")
    if r.returncode:
        log("update failed - nothing committed")
        return 1
    bad = all_sealed()
    if bad:
        log(f"NOT committing: unsealed files {bad}")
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
        log("pushed - Vercel will redeploy; bet-tracker posts the Top 20 an hour before the first tip")
        state[today] = "pushed"
    STATE.write_text(json.dumps(dict(sorted(state.items())[-30:]), indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:
        log(f"FAILED: {e}")
        sys.exit(1)
