"""Turn players + game logs + schedule + book offers into public/board.json for the React site."""
import json
import re
import unicodedata
from collections import defaultdict
from datetime import datetime

import pandas as pd

from . import config

POS_GROUPS = {"PG": "G", "SG": "G", "G": "G", "SF": "F", "PF": "F", "F": "F", "C": "C"}


def pos_group(pos):
    return POS_GROUPS.get((pos or "").split("-")[0].strip().upper(), "")


POS5 = ("PG", "SG", "SF", "PF", "C")


def slot5(pos):
    """Exact lineup slot, or "" when we only know the coarse group."""
    p = (pos or "").split("-")[0].strip().upper()
    return p if p in POS5 else ""


def norm_name(name):
    s = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[.'’]", "", s).replace("-", " ")
    s = re.sub(r"\b(jr|sr|ii|iii|iv)\b", "", s)
    s = re.sub(r"\s+", " ", s).strip()
    return config.NAME_ALIASES.get(s, s)


def et_date(iso_utc):
    return datetime.fromisoformat(iso_utc.replace("Z", "+00:00")).astimezone(config.ET).date().isoformat()


class PlayerMatcher:
    def __init__(self, players):
        self.by_name = defaultdict(list)
        self.by_last = defaultdict(list)
        for p in players.itertuples():
            key = norm_name(p.name)
            self.by_name[key].append(p)
            parts = key.split(" ")
            self.by_last[(parts[-1], parts[0][:1])].append(p)

    def match(self, name, teams):
        key = norm_name(name)
        cands = self.by_name.get(key, [])
        if not cands:
            parts = key.split(" ")
            cands = [p for p in self.by_last.get((parts[-1], parts[0][:1]), []) if p.team in teams]
        if len(cands) > 1:
            cands = [p for p in cands if p.team in teams] or cands
        return cands[0] if len(cands) == 1 else None


def build_games(schedule, offers):
    """Schedule games plus any game a book lists that the schedule didn't have."""
    games = {}
    for g in schedule:
        games[f"{g['date']}_{g['away']}_{g['home']}"] = g
    for o in offers:
        d = et_date(o["tipoff"])
        key = f"{d}_{o['away']}_{o['home']}"
        if key not in games:
            t = datetime.fromisoformat(o["tipoff"].replace("Z", "+00:00")).astimezone(config.ET)
            games[key] = {"date": d, "time": t.strftime("%I:%M %p").lstrip("0"), "tipoff": o["tipoff"],
                          "home": o["home"], "away": o["away"], "status": ""}
    out = [{"id": k, **g} for k, g in games.items()]
    return sorted(out, key=lambda g: (g["tipoff"], g["id"]))


def build_props(offers, players, matcher):
    """Group book offers into one row per (player, category, line)."""
    rows, unmatched, ud_pos = {}, set(), {}
    team_of = dict(zip(players.player_id, players.team))
    for o in offers:
        p = matcher.match(o["name"], {o["away"], o["home"]})
        if p is None:
            unmatched.add(f"{o['name']} ({o['away']} @ {o['home']})")
            continue
        team = team_of[p.player_id]
        if team == o["home"]:
            opp = o["away"]
        elif team == o["away"]:
            opp = o["home"]
        else:
            unmatched.add(f"{o['name']} (roster says {team}, book says {o['away']} @ {o['home']})")
            continue
        if o["pos"]:
            ud_pos[p.player_id] = o["pos"]
        game = f"{et_date(o['tipoff'])}_{o['away']}_{o['home']}"
        key = (p.player_id, o["cat"], o["line"], game)
        row = rows.setdefault(key, {"pid": p.player_id, "cat": o["cat"], "line": o["line"],
                                    "game": game, "opp": opp, "main": False, "books": {}})
        row["main"] = row["main"] or o["main"]
        prev = row["books"].get(o["book"])
        # Prefer a book's main market over its alt/milestone market at the same line.
        if prev is None or (o["main"] and not prev["main"]):
            row["books"][o["book"]] = {"o": o["over"], "u": o["under"], "main": o["main"]}
    props = []
    for r in rows.values():
        r["books"] = [{"b": b, "o": v["o"], "u": v["u"]} for b, v in sorted(r["books"].items())]
        props.append(r)
    return props, sorted(unmatched), ud_pos


def defense_ranks(logs, positions):
    """Per opponent and position group: stat allowed per game and its rank (1 = allows the least)."""
    df = logs[logs.season_type == "Regular Season"].copy()
    cur = df[df.season == config.CURRENT_SEASON]
    gp = cur.groupby("opp").game_id.nunique()
    if len(gp) == 30 and gp.min() >= config.DEF_MIN_CURRENT_GAMES:
        df = cur
    else:
        df = df[df.season.isin(config.SEASONS[-2:])]
    df["pg"] = df.player_id.map(positions).map(pos_group)
    df = df[df.pg != ""]
    if df.empty:
        return {}, {}
    vals = pd.DataFrame(config.category_values(df))
    vals["opp"], vals["pg"] = df.opp.values, df.pg.values
    games = df.groupby("opp").game_id.nunique()
    allowed = vals.groupby(["opp", "pg"]).sum().div(games, axis=0, level="opp")
    ranks = allowed.groupby(level="pg").rank(method="min").astype(int)
    league = allowed.groupby(level="pg").mean()
    defense = defaultdict(dict)
    for (team, pg), row in allowed.iterrows():
        defense[team][pg] = {c: [int(ranks.loc[(team, pg), c]), round(float(row[c]), 2)] for c in config.CATEGORIES}
    league_avg = {pg: {c: round(float(league.loc[pg, c]), 2) for c in config.CATEGORIES} for pg in league.index}
    return dict(defense), league_avg


def defense_by_slot(logs, pos5):
    """Per opponent and exact slot: what they allow per game, and the 1-30 rank.

    Same window rule as defense_ranks(). Players whose slot we only know coarsely
    are left out rather than guessed at, so a slot with a thin sample is simply
    absent instead of quietly wrong. Shooting percentages are totals-based -
    a mean of per-game percentages is not the percentage allowed.
    """
    df = logs[logs.season_type == "Regular Season"].copy()
    cur = df[df.season == config.CURRENT_SEASON]
    gp = cur.groupby("opp").game_id.nunique()
    if len(gp) == 30 and gp.min() >= config.DEF_MIN_CURRENT_GAMES:
        df = cur
    else:
        df = df[df.season.isin(config.SEASONS[-2:])]
    df["slot"] = df.player_id.map(pos5).map(slot5)
    df = df[df.slot != ""]
    if df.empty:
        return {}, {}

    vals = pd.DataFrame(config.category_values(df))
    vals["opp"], vals["slot"] = df.opp.values, df.slot.values
    for c in ("fgm", "fga", "ftm", "fta"):
        vals[c] = df[c].values
    games = df.groupby("opp").game_id.nunique()
    tot = vals.groupby(["opp", "slot"]).sum()
    per = tot.div(games, axis=0, level="opp")

    cats = list(config.CATEGORIES)
    out = {}
    for (team, slot), row in per.iterrows():
        rec = {c: [None, round(float(row[c]), 2)] for c in cats}
        t = tot.loc[(team, slot)]
        rec["fg_pct"] = [None, round(100 * t.fgm / t.fga, 1) if t.fga else None]
        rec["ft_pct"] = [None, round(100 * t.ftm / t.fta, 1) if t.fta else None]
        out.setdefault(team, {})[slot] = rec

    # ranks within each slot: 1 = allows the least
    for cat in cats + ["fg_pct", "ft_pct"]:
        for slot in POS5:
            have = [(t, out[t][slot][cat][1]) for t in out
                    if slot in out[t] and out[t][slot][cat][1] is not None]
            for rank, (t, _) in enumerate(sorted(have, key=lambda x: x[1]), 1):
                out[t][slot][cat][0] = rank

    league = {}
    for slot in POS5:
        vs = [out[t][slot] for t in out if slot in out[t]]
        if vs:
            league[slot] = {c: round(sum(v[c][1] for v in vs if v[c][1] is not None)
                                     / max(1, sum(v[c][1] is not None for v in vs)), 2)
                            for c in cats + ["fg_pct", "ft_pct"]}
    return out, league


def depth_charts(logs, players, pos5):
    """Rotation order per team, by minutes per game in the most recent season
    with games - Rotowire has no depth-chart feed, and minutes played are a
    truer picture of the rotation than a published chart anyway."""
    df = logs.copy()
    for season in reversed(config.SEASONS):
        got = df[df.season == season]
        if len(got):
            df = got
            break
    agg = df.groupby("player_id").agg(mpg=("min", "mean"), gp=("min", "size"))
    name = dict(zip(players.player_id, players.name))
    team = dict(zip(players.player_id, players.team))
    out = {}
    for pid, row in agg.iterrows():
        if pid not in team or row.gp < 3:
            continue
        out.setdefault(team[pid], []).append({
            "pid": pid, "n": name.get(pid, pid), "slot": slot5(pos5.get(pid)),
            "mpg": round(float(row.mpg), 1), "gp": int(row.gp),
        })
    for t in out:
        out[t] = sorted(out[t], key=lambda r: -r["mpg"])[:12]
    return out


INJ_WORDS = {"OUT": "Out", "OFS": "Out for season", "QUES": "Questionable",
             "Q": "Questionable", "PROB": "Probable", "DOUBT": "Doubtful",
             "GTD": "Game-time decision", "SUSP": "Suspended"}


def injury_games(lineups, injuries, players):
    """Today's injuries grouped by game and team.

    Rotowire's injury table currently lists only a handful of players, while its
    lineups page tags every injured player on today's rosters - so the lineup
    tags are the backbone and the table only adds the injury itself (knee,
    groin, ...) where it has the player. Each entry is mapped to a board player
    id when we have one, which is what lets the site split averages into games
    with and without them.
    """
    by_name = {norm_name(n): pid for pid, n in zip(players.player_id, players.name)}
    detail = {norm_name(i["player"]): i for i in injuries or []}
    out = []
    for g in lineups or []:
        teams = {}
        for side, team in (("away", g["away"]), ("home", g["home"])):
            rows, seen = [], set()
            for pl in g["sides"].get(side, {}).get("players", []):
                if not pl.get("inj"):
                    continue
                key = norm_name(pl["name"])
                seen.add(key)
                d = detail.get(key, {})
                rows.append({"n": pl["name"], "pid": by_name.get(key), "pos": pl["pos"],
                             "status": INJ_WORDS.get(pl["inj"].upper(), pl["inj"]),
                             "injury": d.get("injury", "")})
            for key, d in detail.items():          # table rows the page didn't tag
                if d["team"] == team and key not in seen:
                    rows.append({"n": d["player"], "pid": by_name.get(key), "pos": d["position"],
                                 "status": d["status"], "injury": d["injury"]})
            teams[team] = rows
        out.append({"away": g["away"], "home": g["home"], "time": g["time"], "teams": teams})
    return out


def team_pace(logs):
    """Possessions per game for each team, ranked 1 = slowest.

    possessions = FGA + 0.44*FTA - OREB + TOV, summed over a team's players in a
    game. Same most-recent-season window as the depth charts. Rank 1 is the
    slowest so that, like the defence ranks, a high number favours an over.
    """
    df = logs[logs.season_type == "Regular Season"]
    for season in reversed(config.SEASONS):
        got = df[df.season == season]
        if len(got):
            df = got
            break
    if df.empty:
        return {}, None
    poss = (df.fga + 0.44 * df.fta - df.oreb + df.tov).groupby([df.team, df.game_id]).sum()
    per = poss.groupby(level=0).mean().sort_values()
    out = {t: [i + 1, round(float(v), 1)] for i, (t, v) in enumerate(per.items())}
    return out, round(float(per.mean()), 1)


def compact_logs(logs, player_ids):
    seasons = {s: i for i, s in enumerate(config.SEASONS)}
    types = {t: i for i, t in enumerate(config.SEASON_TYPES)}
    df = logs[logs.player_id.isin(player_ids)].sort_values("game_date", ascending=False)
    out = defaultdict(list)
    for r in df.itertuples(index=False):
        wl = r.wl if isinstance(r.wl, str) else ""  # blank W/L reads back from CSV as NaN
        row = [r.game_date, r.opp, int(r.home), seasons.get(r.season, -1), types.get(r.season_type, 0), wl]
        row += [_num(getattr(r, f)) for f in config.STAT_FIELDS]
        out[r.player_id].append(row)
    return dict(out)


def _num(v):
    v = float(v)
    return int(v) if v.is_integer() else round(v, 1)


def write_board(path, *, players, logs, positions, schedule, offers, source, ud_pos_cache,
                lineups=None, injuries=None):
    matcher = PlayerMatcher(players)
    games = build_games(schedule, offers)
    props, unmatched, ud_pos = build_props(offers, players, matcher)
    ud_pos_cache.update(ud_pos)
    defense, league = defense_ranks(logs, positions)
    # Exact slots come from Underdog where we have them, the NBA feed otherwise.
    pos5 = {**{k: v for k, v in positions.items()}, **ud_pos_cache}
    defense5, league5 = defense_by_slot(logs, pos5)
    depth = depth_charts(logs, players, pos5)
    pace, league_pace = team_pace(logs)
    inj_games = injury_games(lineups, injuries, players)

    pmap = {}
    for p in players.itertuples():
        pmap[p.player_id] = {
            "n": p.name, "t": p.team,
            "p": ud_pos_cache.get(p.player_id) or p.pos,
            "g": pos_group(p.pos) or pos_group(ud_pos_cache.get(p.player_id, "")),
            "x": int(p.exp), "img": p.headshot,
        }

    board = {
        "meta": {
            "updated": datetime.now(config.ET).strftime("%Y-%m-%d %I:%M %p ET"),
            "today": datetime.now(config.ET).date().isoformat(),
            "source": source, "seasons": config.SEASONS, "season_types": config.SEASON_TYPES,
            "current": config.CURRENT_SEASON, "stat_fields": config.STAT_FIELDS,
            "categories": config.CATEGORIES, "unmatched": unmatched,
        },
        "players": pmap,
        "logs": compact_logs(logs, set(pmap)),
        "games": games,
        "props": props,
        "defense": defense,
        "league": league,
        "defense5": defense5,
        "league5": league5,
        "depth": depth,
        "lineups": lineups or [],
        "injuries": injuries or [],
        "injury_games": inj_games,
        "pace": pace,
        "league_pace": league_pace,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write then rename so the dev server never serves a half-written file.
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(board, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)
    return board
