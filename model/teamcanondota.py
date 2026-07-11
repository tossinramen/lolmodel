from collections import defaultdict
from itertools import combinations

MIN_SHARED = 3          
MIN_GAMES = 6          
CORE_SIZE = 5

GENERIC = {"ss", ".", "..", "-", "--", "chad", "impact", "hint", "yvs",
           "smurf", "player", "pos5", "pos4", "carry", "mid"}


OFFICIAL = ["BetBoom Team", "PARIVISION", "Tundra Esports", "Team Spirit",
            "Team Falcons", "Team Liquid", "Natus Vincere", "Nigma Galaxy",
            "Aurora Gaming", "Xtreme Gaming", "GamerLegion", "HEROIC",
            "Team Yandex", "Virtus.pro", "MOUZ", "OG", "PSG.LGD",
            "LGD Gaming", "Vici Gaming", "1win", "PlayTime", "paiN Gaming",
            "Two Move", "Power Rangers", "L1GA TEAM", "Pipsqueak",
            "Yellow Submarine", "REKONIX", "Zero Tenacity", "GLYPH",
            "Team Lynx", "Team Resilience", "Team Nemesis", "IC x Insanity",
            "Nemiga Gaming", "MODUS", "Yakult Brothers", "Vp.Prodigy",
            "Team Tidebound"]
OFFICIAL_SET = set(OFFICIAL)


def team_ok(t):
    return isinstance(t, str) and t.strip().lower() not in ("", "unknown",
                                                            "nan", "none")


def build_team_aliases(games):
    """games: output of load_matches(). Returns {name: canonical_name}."""
    usage = defaultdict(lambda: defaultdict(int))
    n_games = defaultdict(int)
    for g in games:
        for side in ("radiant", "dire"):
            t = g[f"{side}_team"]
            if not team_ok(t):
                continue
            n_games[t] += 1
            for p in g[side]:
                key = p["pkey"]
                if key and key not in GENERIC:
                    usage[t][key] += 1

    core = {t: frozenset(k for k, _ in
                         sorted(ps.items(), key=lambda kv: -kv[1])[:CORE_SIZE])
            for t, ps in usage.items() if n_games[t] >= MIN_GAMES}

   
    parent = {t: t for t in core}

    def find(t):
        while parent[t] != t:
            parent[t] = parent[parent[t]]
            t = parent[t]
        return t

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    
    by_player = defaultdict(set)
    for t, ps in core.items():
        for p in ps:
            by_player[p].add(t)
    checked = set()
    for teams in by_player.values():
        for a, b in combinations(sorted(teams), 2):
            if (a, b) in checked:
                continue
            checked.add((a, b))
            # two distinct official orgs are never the same team, even if
            # nickname-keyed cores overlap (stand-ins, generic names)
            if a in OFFICIAL_SET and b in OFFICIAL_SET:
                continue
            if len(core[a] & core[b]) >= MIN_SHARED:
                union(a, b)

    groups = defaultdict(list)
    for t in core:
        groups[find(t)].append(t)

    aliases = {}
    for members in groups.values():
        if len(members) < 2:
            continue
        official = [t for t in members if t in OFFICIAL_SET]
        if len(official) > 1:
            # transitive merge chained two real orgs together - too risky
            continue
        canon = official[0] if official else max(members,
                                                 key=lambda t: n_games[t])
        for t in members:
            if t != canon:
                aliases[t] = canon
    if aliases:
        print(f"  team aliases: merged {len(aliases)} names into "
              f"{len(set(aliases.values()))} canonical teams")
        for a, c in sorted(aliases.items(), key=lambda kv: kv[1]):
            print(f"    {a}  ->  {c}")
    return aliases


def apply_aliases(games, aliases):
    for g in games:
        g["radiant_team"] = aliases.get(g["radiant_team"], g["radiant_team"])
        g["dire_team"] = aliases.get(g["dire_team"], g["dire_team"])
        
        try:
            from dota_model import is_tier1
            g["tier1"] = is_tier1(g["radiant_team"]) or is_tier1(g["dire_team"])
        except ImportError:
            pass
    return games