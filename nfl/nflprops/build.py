"""Assemble nfl_board.json in the same shape as the NBA board, so the site's
board UI renders it unchanged: players, per-game logs, upcoming games, props,
defence vs position, pace, depth and the injury report - plus a `meta` block
describing what is football-specific (categories, positions, table columns)."""
import json
from collections import defaultdict
from datetime import datetime, timedelta

import pandas as pd

from . import config
from .source import norm_name


def _game_rows(sched):
    s = sched.set_index("game_id")
    return s[["gameday", "home_team", "away_team", "home_score", "away_score"]]


def player_logs(weekly, snaps, sched):
    """One row per player-game with date, venue, result and the board's fields."""
    df = weekly[weekly.season_type.isin(config.SEASON_TYPES)].copy()
    df = df.join(_game_rows(sched), on="game_id", how="inner")
    df["home"] = (df.team == df.home_team).astype(int)
    own = df.home_score.where(df.home == 1, df.away_score)
    opp = df.away_score.where(df.home == 1, df.home_score)
    df["wl"] = ["" if pd.isna(a) else ("W" if a > b else "L" if a < b else "T")
                for a, b in zip(own, opp)]
    for f, col in config.STAT_SOURCE.items():
        df[f] = pd.to_numeric(df[col], errors="coerce").fillna(0)
    df["key"] = df.player_display_name.map(norm_name)
    snap = snaps.drop_duplicates(["game_id", "team", "key"]).set_index(["game_id", "team", "key"])
    df = df.join(snap, on=["game_id", "team", "key"])
    df["snap"] = (df.offense_pct.fillna(0) * 100).round().astype(int)
    df["group"] = df.position.map(config.POS_GROUP).fillna("")
    df = df.rename(columns={"opponent_team": "opp", "gameday": "date"})
    return df


def _cat_values(df):
    return {c: sum(df[f] for f in fields) for c, (_, fields) in config.CATEGORIES.items()}


def _window(df, games_per_team):
    """Current season once every team has enough games in it, else the last two."""
    cur = df[df.season == config.CURRENT_SEASON]
    gp = cur.groupby("opp").game_id.nunique()
    if len(gp) >= 32 and gp.min() >= games_per_team:
        return cur
    return df[df.season.isin(config.SEASONS[-2:])]


def defense_ranks(logs):
    """What each defence allows per game to each position group, ranked 1 = allows least."""
    df = _window(logs[(logs.season_type == "REG") & logs.group.isin(config.POSITIONS)],
                 config.DEF_MIN_CURRENT_GAMES)
    if df.empty:
        return {}, {}
    vals = pd.DataFrame(_cat_values(df))
    vals["opp"], vals["group"], vals["game_id"] = df.opp.values, df.group.values, df.game_id.values
    per_game = vals.groupby(["opp", "group", "game_id"]).sum()
    games = df.groupby("opp").game_id.nunique()
    allowed = per_game.groupby(level=["opp", "group"]).sum().div(games, axis=0, level="opp")
    ranks = allowed.groupby(level="group").rank(method="min").astype(int)
    defense = defaultdict(dict)
    for (team, grp), row in allowed.iterrows():
        defense[team][grp] = {c: [int(ranks.loc[(team, grp), c]), round(float(row[c]), 2)]
                              for c in config.CATEGORIES}
    league = allowed.groupby(level="group").mean()
    league = {g: {c: round(float(league.loc[g, c]), 2) for c in config.CATEGORIES} for g in league.index}
    return dict(defense), league


def team_pace(weekly, sched):
    """Offensive plays per game (pass attempts + sacks + carries), rank 1 = slowest."""
    df = weekly[weekly.season_type == "REG"]
    df = df[df.season == config.CURRENT_SEASON] if (df.season == config.CURRENT_SEASON).any() else df
    plays = (df.attempts.fillna(0) + df.sacks_suffered.fillna(0) + df.carries.fillna(0))
    per = plays.groupby([df.team, df.game_id]).sum().groupby(level=0).mean().sort_values()
    if per.empty:
        return {}, None
    return ({t: [i + 1, round(float(v), 1)] for i, (t, v) in enumerate(per.items())},
            round(float(per.mean()), 1))


DEPTH_SIZE = {"QB": 2, "RB": 3, "WR": 5, "TE": 3}


def depth_charts(logs, players):
    """Each team's skill-position pecking order by average snap share."""
    df = logs[logs.player_id.isin(set(players.player_id))]
    for season in reversed(config.SEASONS):
        got = df[df.season == season]
        if len(got):
            df = got
            break
    agg = df.groupby("player_id").agg(snap=("snap", "mean"), gp=("snap", "size"))
    info = players.set_index("player_id")
    out = defaultdict(list)
    for pid, row in agg.iterrows():
        if pid not in info.index:
            continue
        p = info.loc[pid]
        grp = config.POS_GROUP.get(p.pos, "")
        if grp:
            out[p.team].append({"pid": pid, "n": p["name"], "slot": grp,
                                "mpg": round(float(row.snap)), "gp": int(row.gp)})
    for team, rows in out.items():
        keep = []
        for grp in config.POSITIONS:
            mine = sorted([r for r in rows if r["slot"] == grp], key=lambda r: -r["mpg"])
            keep += mine[:DEPTH_SIZE[grp]]
        out[team] = keep
    return dict(out)


def _status(row):
    """The game-status designation if there is one yet, else the practice note."""
    rep = row.get("report_status")
    if isinstance(rep, str) and rep:
        return rep
    prac = row.get("practice_status") or ""
    if prac.startswith("Did Not"):
        return "DNP (practice)"
    if prac.startswith("Limited"):
        return "Limited (practice)"
    return ""


def injury_games(games, injuries, players):
    ids = set(players.player_id)
    by_team = defaultdict(list)
    for r in (injuries.to_dict("records") if len(injuries) else []):
        st = _status(r)
        if not st:
            continue
        by_team[r["team"]].append({
            "n": r["full_name"], "pid": r["gsis_id"] if r["gsis_id"] in ids else None,
            "pos": r.get("position") or "", "status": st,
            "injury": r.get("report_primary_injury") or r.get("practice_primary_injury") or "",
        })
    order = {"Out": 0, "Doubtful": 1, "Questionable": 2}
    for rows in by_team.values():
        rows.sort(key=lambda x: (order.get(x["status"], 3), x["n"]))
    return [{"away": g["away"], "home": g["home"], "time": f"{g['date'][5:]} {g['time']}",
             "teams": {g["away"]: by_team.get(g["away"], []), g["home"]: by_team.get(g["home"], [])}}
            for g in games]


def _et(iso):
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(config.ET)


def build_games(sched, offers):
    today = datetime.now(config.ET).date()
    end = today + timedelta(days=config.LOOKAHEAD_DAYS)
    games = {}
    up = sched[(pd.to_datetime(sched.gameday).dt.date >= today) &
               (pd.to_datetime(sched.gameday).dt.date <= end)]
    for g in up.itertuples():
        t = datetime.strptime(f"{g.gameday} {g.gametime}", "%Y-%m-%d %H:%M").replace(tzinfo=config.ET)
        games[f"{g.gameday}_{g.away_team}_{g.home_team}"] = {
            "date": g.gameday, "time": t.strftime("%I:%M %p").lstrip("0"),
            "tipoff": t.isoformat(), "home": g.home_team, "away": g.away_team,
            "spread": None if pd.isna(g.spread_line) else float(g.spread_line),
            "total": None if pd.isna(g.total_line) else float(g.total_line)}
    for o in offers:
        t = _et(o["tipoff"])
        key = f"{t.date().isoformat()}_{o['away']}_{o['home']}"
        if key not in games:
            games[key] = {"date": t.date().isoformat(), "time": t.strftime("%I:%M %p").lstrip("0"),
                          "tipoff": o["tipoff"], "home": o["home"], "away": o["away"]}
    return sorted(({"id": k, **g} for k, g in games.items()), key=lambda g: (g["tipoff"], g["id"]))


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


def build_props(offers, players):
    """Group book offers into one row per (player, category, line, game)."""
    matcher = PlayerMatcher(players)
    team_of = dict(zip(players.player_id, players.team))
    rows, unmatched = {}, set()
    for o in offers:
        p = matcher.match(o["name"], {o["away"], o["home"]})
        if p is None:
            unmatched.add(f"{o['name']} ({o['away']} @ {o['home']})")
            continue
        team = team_of[p.player_id]
        if team not in (o["home"], o["away"]):
            unmatched.add(f"{o['name']} (roster says {team}, book says {o['away']} @ {o['home']})")
            continue
        opp = o["away"] if team == o["home"] else o["home"]
        game = f"{_et(o['tipoff']).date().isoformat()}_{o['away']}_{o['home']}"
        key = (p.player_id, o["cat"], o["line"], game)
        row = rows.setdefault(key, {"pid": p.player_id, "cat": o["cat"], "line": o["line"],
                                    "game": game, "opp": opp, "main": False, "books": {}})
        row["main"] = row["main"] or o["main"]
        prev = row["books"].get(o["book"])
        if prev is None or (o["main"] and not prev["main"]):
            row["books"][o["book"]] = {"o": o["over"], "u": o["under"], "main": o["main"]}
    props = []
    for r in rows.values():
        r["books"] = [{"b": b, "o": v["o"], "u": v["u"]} for b, v in sorted(r["books"].items())]
        props.append(r)
    return props, sorted(unmatched)


def compact_logs(logs, player_ids):
    seasons = {s: i for i, s in enumerate(config.SEASONS)}
    types = {t: i for i, t in enumerate(config.SEASON_TYPES)}
    df = logs[logs.player_id.isin(player_ids)].sort_values("date", ascending=False)
    out = defaultdict(list)
    for r in df.itertuples(index=False):
        row = [r.date, r.opp, int(r.home), seasons.get(r.season, -1), types.get(r.season_type, 0), r.wl]
        row += [int(getattr(r, f)) for f in config.STAT_FIELDS]
        out[r.player_id].append(row)
    return dict(out)


def write_board(path, *, players, weekly, snaps, sched, injuries, offers):
    logs = player_logs(weekly, snaps, sched)
    games = build_games(sched, offers)
    props, unmatched = build_props(offers, players)
    defense, league = defense_ranks(logs)
    pace, league_pace = team_pace(weekly, sched)

    # Keep players who have played or have a line - not every practice-squad name.
    keep = set(logs.player_id) | {p["pid"] for p in props}
    roster = players[players.player_id.isin(keep)]
    pmap = {p.player_id: {"n": p.name, "t": p.team, "p": p.pos, "g": config.POS_GROUP.get(p.pos, ""),
                          "x": int(p.exp), "img": p.headshot}
            for p in roster.itertuples()}

    board = {
        "meta": {
            "sport": "nfl",
            "updated": datetime.now(config.ET).strftime("%Y-%m-%d %I:%M %p ET"),
            "today": datetime.now(config.ET).date().isoformat(),
            "source": "nflverse", "seasons": [str(s) for s in config.SEASONS],
            "season_types": config.SEASON_TYPES, "current": str(config.CURRENT_SEASON),
            "stat_fields": config.STAT_FIELDS,
            "categories": {k: v[0] for k, v in config.CATEGORIES.items()},
            "cat_sums": {k: v[1] for k, v in config.CATEGORIES.items()},
            "pos_cats": config.POS_CATS, "parlay_cats": config.PARLAY_CATS,
            "def_cats": config.DEF_CATS, "positions": config.POSITIONS,
            "stat_columns": {k: [list(c) for c in v] for k, v in config.STAT_COLUMNS.items()},
            "usage": {"field": "snap", "label": "SNAP%", "unit": "%"},
            "pace_label": "PLAYS/G",
            "unmatched": unmatched,
        },
        "players": pmap,
        "logs": compact_logs(logs, set(pmap)),
        "games": games,
        "props": props,
        "defense": defense,
        "league": league,
        # Positions ARE the slots in football, so the matchup table reads the same data.
        "defense5": defense,
        "league5": league,
        "depth": depth_charts(logs, players),
        "injury_games": injury_games(games, injuries, players),
        "pace": pace,
        "league_pace": league_pace,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(board, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)
    return board
