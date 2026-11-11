"""DraftKings salary files: dfs/NBA<MMDDYYYY>.csv, the export button on the draft page."""
import re
from collections import Counter
from datetime import datetime

import numpy as np
import pandas as pd

from nbaprops import config
from nbaprops.build import norm_name

DFS_DIR = config.ROOT.parent / "dfs"
OUT_DIR = DFS_DIR / "out"
SLOTS = ["PG", "SG", "SF", "PF", "C", "G", "F", "UTIL"]
CAP = 50_000
# DraftKings' abbreviations where they differ from the board's
DK_TEAM = {"NY": "NYK", "GS": "GSW", "SA": "SAS", "NO": "NOP", "PHO": "PHX", "UTAH": "UTA", "WSH": "WAS",
           "BRK": "BKN", "BK": "BKN", "CHO": "CHA"}
# chance he plays, from the tag in DraftKings' Status column
P_STATUS = {"O": 0.0, "OUT": 0.0, "IR": 0.0, "INJ": 0.0, "SUSP": 0.0, "D": 0.15, "DOUBTFUL": 0.15,
            "Q": 0.5, "GTD": 0.5, "DTD": 0.6, "P": 0.9, "PROBABLE": 0.9}
GAME_RE = re.compile(r"^\s*(\w+)\s*@\s*(\w+)\s+(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2}\s*[AP]M)", re.I)


def team(t):
    t = str(t).strip().upper()
    return DK_TEAM.get(t, t)


def read(path):
    """One row per player: name, dk_id, name_id, slots, salary, team, opp, game (the board's id),
    tip, avg (DraftKings' season average), status. Rows without a scheduled game are dropped."""
    df = pd.read_csv(path)
    df.columns = [c.strip() for c in df.columns]
    rows = []
    for r in df.to_dict("records"):
        m = GAME_RE.match(str(r.get("Game Info", "")))
        if not m or pd.isna(r.get("Salary")):
            continue
        away, home = team(m.group(1)), team(m.group(2))
        d = datetime.strptime(m.group(3), "%m/%d/%Y").date()
        tip = datetime.strptime(f"{m.group(3)} {m.group(4).replace(' ', '').upper()}", "%m/%d/%Y %I:%M%p")
        t = team(r["TeamAbbrev"])
        slots = [s.strip().upper() for s in str(r["Roster Position"]).split("/")]
        status = "" if pd.isna(r.get("Status")) else str(r.get("Status")).strip().upper()
        avg = pd.to_numeric(r.get("AvgPointsPerGame"), errors="coerce")
        rows.append({"name": str(r["Name"]).strip(), "dk_id": int(r["ID"]), "name_id": str(r["Name + ID"]).strip(),
                     "pos": str(r["Position"]).strip(), "slots": tuple(s for s in SLOTS if s in slots),
                     "salary": int(r["Salary"]), "team": t, "opp": home if t == away else away, "home": t == home,
                     "game": f"{d.isoformat()}_{away}_{home}", "date": d.isoformat(), "tip": tip,
                     "avg": 0.0 if pd.isna(avg) else float(avg), "status": status,
                     "p_dk": P_STATUS.get(status, 1.0 if not status else 0.5)})
    return pd.DataFrame(rows)


def slate_date(sl):
    return Counter(sl.date).most_common(1)[0][0] if len(sl) else None


def find(day):
    """Salary files in dfs/ whose games are on `day` (YYYY-MM-DD), oldest first."""
    out = []
    for f in sorted(DFS_DIR.glob("*.csv"), key=lambda f: f.stat().st_mtime):
        try:
            sl = read(f)
        except Exception:
            continue
        if len(sl) and slate_date(sl) == day:
            out.append(f)
    return out


def match(sl, board):
    """Adds pid (the board's player id, or -1): by name on his team, then by last name +
    initial on his team, then by a name that is unique in the league (traded since the roster pull)."""
    by_team, by_last, by_name = {}, {}, {}
    for pid, p in board["players"].items():
        k = norm_name(p["n"])
        by_team[(p["t"], k)] = int(pid)
        parts = k.split(" ")
        by_last.setdefault((p["t"], parts[-1], parts[0][:1]), []).append(int(pid))
        by_name.setdefault(k, []).append(int(pid))
    pids = []
    for r in sl.itertuples():
        k = norm_name(r.name)
        pid = by_team.get((r.team, k))
        if pid is None:
            parts = k.split(" ")
            c = by_last.get((r.team, parts[-1], parts[0][:1]), [])
            pid = c[0] if len(c) == 1 else None
        if pid is None:
            c = by_name.get(k, [])
            pid = c[0] if len(c) == 1 else None
        pids.append(-1 if pid is None else pid)
    sl = sl.assign(pid=pids)
    # two salary rows on one board player: keep the first (the better name match), unmatch the rest
    dup = sl.pid.ge(0) & sl.duplicated("pid", keep="first")
    sl.loc[dup, "pid"] = -1
    return sl


def eligibility(sl):
    """[players x 8] True where he may fill the slot."""
    return np.array([[s in r for s in SLOTS] for r in sl.slots], dtype=bool)
