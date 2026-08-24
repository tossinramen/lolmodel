"""Build player champion pools from the cleaned OraclesElixir match data.

Replaces the old gol.gg scrape (scripts/player_champions.py), which covered
only a slice of recent play and undercounted badly - Inspired came out at 37
champions / 30 Sejuani games against a true 51 / 50.

State lives in data/player_champion_index.json. Closed seasons (2014 .. last
year) are counted once and FROZEN there; the current season is recounted from
its cleaned CSV on every run and layered on top. So a new 2026 drop costs one
pass over 2026 instead of thirteen, the committed state file only changes when
a season rolls over (rather than growing git by ~9MB a day), and the result can
never drift from the source data. Use --rebuild to rebuild the frozen base.

Outputs (same shapes the site already consumes, so serve.py needs no change):
  data/player_champions.csv            Player,Champion,Games,Wins,Win Rate,KDA
  model/artifacts/player_stats.json    {"player|champ": [winrate, games]}

Run:  python scripts/build_player_champions.py
      python scripts/build_player_champions.py --rebuild
      python scripts/build_player_champions.py --player inspired
"""
import argparse
import glob
import json
import os
import re
import sys
from collections import defaultdict
from difflib import SequenceMatcher

import pandas as pd

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
HISTORY = os.path.join(DATA, "history")
ARTIFACTS = os.path.join(BASE, "model", "artifacts")
STATE = os.path.join(DATA, "player_champion_index.json")
CSV_OUT = os.path.join(DATA, "player_champions.csv")
JSON_OUT = os.path.join(ARTIFACTS, "player_stats.json")

# Must match model/serve.py exactly or the site's lookups miss.
ALIASES = {"nunuwillump": "nunu", "wukong": "monkeyking",
           "renataglasc": "renata"}

# --- IGN-change detection thresholds -------------------------------------
NAME_SIM = 0.75        # difflib ratio, for pairs that are NOT tag variants
MAX_GAP_DAYS = 400     # old name's last game -> new name's first game
MIN_GAMES = 5          # ignore rare spellings below this on both sides
OVERLAP_GRACE = 21     # days the two names may overlap and still be one player

PLAYER_FIELDS = ("playername", "champion", "result", "teamname",
                 "position", "kills", "deaths", "assists")


def norm_champ(name):
    key = re.sub(r"[^a-z]", "", str(name or "").lower())
    return ALIASES.get(key, key)


def norm_player(name):
    return str(name or "").strip().lower()


def tkey(s):
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def blank_state():
    return {"version": 2, "frozen_years": [], "stats": {}, "players": {}}


def load_state(rebuild=False):
    if rebuild or not os.path.exists(STATE):
        return blank_state()
    with open(STATE, encoding="utf-8") as f:
        st = json.load(f)
    if st.get("version") != 2:          # v1 tracked gameids; base is now frozen
        return blank_state()
    st.setdefault("frozen_years", [])
    st.setdefault("stats", {})
    st.setdefault("players", {})
    return st


def season_files():
    """[(year, path)] for every cleaned season, oldest first.

    history/ holds 2014-2022; data/ holds 2023 onward. One file per season, so
    two files never share a gameid.
    """
    out = []
    for path in (sorted(glob.glob(os.path.join(HISTORY, "lol_data_*_cleaned.csv")))
                 + sorted(glob.glob(os.path.join(DATA, "lol_data_*_cleaned.csv")))):
        m = re.search(r"lol_data_(\d{4})_cleaned", os.path.basename(path))
        if m:
            out.append((int(m.group(1)), path))
    out.sort()
    return out


def ingest(files, stats, players):
    """Fold [(year, path)] into stats/players. Returns games counted."""
    seen = set()
    added = 0

    for _year, path in files:
        head = pd.read_csv(path, nrows=0)
        need = [c for c in ("gameid", "date") if c in head.columns]
        for i in range(1, 11):
            need += [f"player{i}_{s}" for s in PLAYER_FIELDS
                     if f"player{i}_{s}" in head.columns]
        df = pd.read_csv(path, usecols=need, low_memory=False)

        gids = df["gameid"].astype(str).values
        dates = (df["date"].astype(str).str.slice(0, 10).values
                 if "date" in df.columns else [""] * len(df))

        blank = pd.Series([None] * len(df))
        slots = []
        for i in range(1, 11):
            pn = f"player{i}_playername"
            if pn not in df.columns:
                continue

            def col(suffix, numeric=False):
                c = f"player{i}_{suffix}"
                if c not in df.columns:
                    return blank.values
                return (pd.to_numeric(df[c], errors="coerce").values
                        if numeric else df[c].values)

            slots.append((col("playername"), col("champion"),
                          col("result", True), col("teamname"),
                          col("position"), col("kills", True),
                          col("deaths", True), col("assists", True)))

        new_here = 0
        for r in range(len(df)):
            gid = gids[r]
            if gid in seen:
                continue
            seen.add(gid)
            new_here += 1
            d = dates[r]
            for (pn, ch, res, tm, pos, kk, dd, aa) in slots:
                p = norm_player(pn[r])
                c = norm_champ(ch[r])
                if not p or p == "nan" or not c:
                    continue
                key = f"{p}|{c}"
                s = stats.get(key)
                if s is None:
                    s = stats[key] = [0, 0, 0, 0, 0]
                s[0] += 1
                s[1] += 1 if res[r] == 1 else 0
                for idx, v in ((2, kk[r]), (3, dd[r]), (4, aa[r])):
                    if v is not None and v == v:          # not None / NaN
                        s[idx] += int(v)

                t = "" if tm[r] is None else str(tm[r]).strip()
                if t == "nan":
                    t = ""
                po = "" if pos[r] is None else str(pos[r]).strip().lower()
                if po == "nan":
                    po = ""

                pr = players.get(p)
                if pr is None:
                    # seed first/last team here: the creating row is the only
                    # one the < / > date comparisons below can never fire on.
                    pr = players[p] = {"g": 0, "teams": {}, "pos": {},
                                       "first": d, "last": d,
                                       "first_team": t or None,
                                       "last_team": t or None}
                pr["g"] += 1
                if t:
                    pr["teams"][t] = pr["teams"].get(t, 0) + 1
                if po:
                    pr["pos"][po] = pr["pos"].get(po, 0) + 1
                if d:
                    if not pr["first"] or d < pr["first"]:
                        pr["first"] = d
                        pr["first_team"] = t or pr["first_team"]
                    if not pr["last"] or d >= pr["last"]:
                        pr["last"] = d
                        pr["last_team"] = t or pr["last_team"]
        added += new_here
        print(f"  {os.path.relpath(path, BASE):<46} {new_here:>6} games")

    return added


def _days(a, b):
    """Days from a to b; a huge number if either date is unusable.

    Must never return NaN: every comparison against NaN is False, which would
    wave the pair straight past the adjacency check.
    """
    try:
        delta = (pd.Timestamp(b) - pd.Timestamp(a)).days
    except Exception:
        return 10 ** 6
    return 10 ** 6 if delta != delta else delta


def strip_tag(name):
    """'vk velbellys' -> 'velbellys'. Team prefixes are the common case."""
    parts = str(name).split()
    if len(parts) > 1 and len(parts[0]) <= 4:
        return " ".join(parts[1:]).strip()
    return str(name)


def same_person(a, b):
    """(is_match, similarity). Tag variants are accepted outright; anything
    else has to clear NAME_SIM, which is deliberately strict - a bad merge
    silently fuses two players' champion pools."""
    ka, kb = tkey(a), tkey(b)
    if not ka or not kb:
        return False, 0.0
    sa, sb = tkey(strip_tag(a)), tkey(strip_tag(b))
    if sa and sb and (sa == sb or sa == kb or ka == sb):
        return True, 1.0
    sim = SequenceMatcher(None, ka, kb).ratio()
    if sim >= NAME_SIM:
        return True, sim
    if (ka in kb or kb in ka) and min(len(ka), len(kb)) >= 5:
        return True, sim
    return False, sim


def detect_aliases(players, verbose=False):
    """Find IGN changes: same team, adjacent careers, similar name, same role.

    Conservative on purpose - a wrong merge silently fuses two players' pools.
    Returns {old_ign: current_ign}.
    """
    by_team = defaultdict(list)
    for p, pr in players.items():
        if pr["g"] < MIN_GAMES:
            continue
        for t in pr["teams"]:
            by_team[tkey(t)].append(p)

    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    pairs = []
    for team, names in by_team.items():
        if len(names) < 2:
            continue
        for i in range(len(names)):
            for j in range(i + 1, len(names)):
                a, b = names[i], names[j]
                pa, pb = players[a], players[b]
                if pa["last"] > pb["last"]:        # order old -> new
                    a, b, pa, pb = b, a, pb, pa
                gap = _days(pa["last"], pb["first"])
                if gap < -OVERLAP_GRACE or gap > MAX_GAP_DAYS:
                    continue
                ra = max(pa["pos"], key=pa["pos"].get) if pa["pos"] else ""
                rb = max(pb["pos"], key=pb["pos"].get) if pb["pos"] else ""
                if ra and rb and ra != rb:
                    continue
                # the handoff must happen on this team
                if tkey(pa["last_team"]) != team or tkey(pb["first_team"]) != team:
                    continue
                ok, sim = same_person(a, b)
                if not ok:
                    continue
                pairs.append((a, b, sim, gap))
                union(a, b)

    groups = defaultdict(list)
    for p in list(parent):
        groups[find(p)].append(p)
    alias = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        canon = max(members, key=lambda m: players[m]["last"])
        for m in members:
            if m != canon:
                alias[m] = canon

    if verbose and pairs:
        print(f"\nIGN changes detected ({len(alias)} names merged into "
              f"{len(set(alias.values()))} players):")
        for a, b, sim, gap in sorted(pairs, key=lambda x: -x[2]):
            gs = "?" if gap >= 10 ** 6 else f"{gap}d"
            print(f"  {a:>18} -> {b:<18} sim={sim:.2f} gap={gs:>5}  "
                  f"({players[a]['g']}g / {players[b]['g']}g)")
    return alias


def fold(stats, alias):
    """Apply the alias map, returning stats keyed by current IGN."""
    out = defaultdict(lambda: [0, 0, 0, 0, 0])
    for key, v in stats.items():
        p, _, c = key.partition("|")
        tgt = out[f"{alias.get(p, p)}|{c}"]
        for i in range(5):
            tgt[i] += v[i]
    return dict(out)


def main():
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rebuild", action="store_true",
                    help="discard the index and recount every season")
    ap.add_argument("--player", help="print one player's pool after building")
    ap.add_argument("--no-alias", action="store_true",
                    help="skip IGN-change merging")
    a = ap.parse_args()

    files = season_files()
    if not files:
        sys.exit("No cleaned season files found - run scripts/clean_data.py first.")
    current = max(y for y, _ in files)
    frozen_files = [(y, p) for y, p in files if y < current]
    live_files = [(y, p) for y, p in files if y == current]
    need = sorted({y for y, _ in frozen_files})

    state = load_state(a.rebuild)
    if state.get("frozen_years") != need:
        missing = sorted(set(need) - set(state.get("frozen_years", [])))
        print(f"building frozen base for {need[0]}-{need[-1]} "
              f"({len(need)} seasons)" if need else "no closed seasons found")
        if state.get("frozen_years") and missing:
            print(f"  (base was missing {missing})")
        state = blank_state()
        ingest(frozen_files, state["stats"], state["players"])
        state["frozen_years"] = need
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, separators=(",", ":"))
        print(f"  froze {len(state['players'])} players / "
              f"{len(state['stats'])} pools -> {os.path.relpath(STATE, BASE)}")
    else:
        print(f"frozen base: {need[0]}-{need[-1]}, "
              f"{len(state['players'])} players, {len(state['stats'])} pools")

    # Layer the current season on a copy so the frozen base on disk stays put.
    stats = {k: list(v) for k, v in state["stats"].items()}
    players = {k: {**v, "teams": dict(v["teams"]), "pos": dict(v["pos"])}
               for k, v in state["players"].items()}
    print()
    print(f"counting {current}:")
    live = ingest(live_files, stats, players)
    print()
    print(f"{current}: {live} games -> {len(players)} players, "
          f"{len(stats)} pools total")

    alias = {} if a.no_alias else detect_aliases(players, verbose=True)
    folded = fold(stats, alias)

    os.makedirs(ARTIFACTS, exist_ok=True)

    rows, js = [], {}
    for key, (g, w, k, d, ast_) in folded.items():
        p, _, c = key.partition("|")
        wr = w / g if g else 0.0
        kda = (k + ast_) / d if d else float(k + ast_)
        rows.append((p, c, g, w, f"{100 * wr:.4f}%", round(kda, 2)))
        js[key] = [round(wr, 4), g]

    rows.sort(key=lambda r: (r[0], -r[2]))
    pd.DataFrame(rows, columns=["Player", "Champion", "Games", "Wins",
                                "Win Rate", "KDA"]).to_csv(CSV_OUT, index=False)
    with open(JSON_OUT, "w", encoding="utf-8") as f:
        json.dump(js, f, separators=(",", ":"))

    print(f"\nwrote {os.path.relpath(CSV_OUT, BASE)} ({len(rows)} rows)")
    print(f"wrote {os.path.relpath(JSON_OUT, BASE)} ({len(js)} keys)")

    if a.player:
        p = norm_player(a.player)
        p = alias.get(p, p)
        mine = sorted(((key.partition("|")[2], v) for key, v in folded.items()
                       if key.startswith(p + "|")), key=lambda x: -x[1][0])
        tot = sum(v[0] for _, v in mine)
        print(f"\n{p}: {tot} games over {len(mine)} champions")
        for c, (g, w, k, d, asst) in mine[:15]:
            print(f"  {c:<16} {g:>4}g  {100 * w / g:>5.1f}%  "
                  f"KDA {((k + asst) / d if d else 0):.2f}")


if __name__ == "__main__":
    main()
