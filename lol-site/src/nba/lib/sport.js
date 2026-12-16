const NBA = {
  sport: "nba",
  league: "NBA",
  store: "",
  positions: ["PG", "SG", "SF", "PF", "C"],
  defCats: [["pts", "PTS"], ["fg_pct", "FG%"], ["ft_pct", "FT%"], ["fg3m", "3PM"],
    ["reb", "REB"], ["ast", "AST"], ["stl", "STL"], ["blk", "BLK"],
    ["pra", "PRA"], ["pr", "P+R"], ["pa", "P+A"], ["ra", "R+A"]],
  parlayCats: ["pts", "reb", "ast", "pr", "pa", "ra", "pra"],
  posCats: null,
  usage: { field: "min", label: "MIN", depth: "mpg" },
  paceLabel: "poss/g",
  injurySource: "Rotowire",
  hasLineups: true,
  seasonCols: () => [
    { l: "GP", gp: true }, { l: "MIN", avg: "min" }, { l: "PTS", avg: "pts" },
    { l: "REB", avg: "reb" }, { l: "AST", avg: "ast" }, { l: "STL", avg: "stl" },
    { l: "BLK", avg: "blk" }, { l: "TOV", avg: "tov" },
    { l: "FG%", pct: ["fgm", "fga"] }, { l: "3P%", pct: ["fg3m", "fg3a"] },
    { l: "FT%", pct: ["ftm", "fta"] }],
  boxCols: () => [
    { l: "MIN", f: "min", dec: true }, { l: "PTS", f: "pts" }, { l: "REB", f: "reb" },
    { l: "AST", f: "ast" }, { l: "STL", f: "stl" }, { l: "BLK", f: "blk" }, { l: "TOV", f: "tov" },
    { l: "FG", ma: ["fgm", "fga"] }, { l: "3P", ma: ["fg3m", "fg3a"] }, { l: "FT", ma: ["ftm", "fta"] }],
};

export function sportProfile(meta) {
  if (meta.sport !== "nfl") return NBA;
  const cols = P => (meta.stat_columns[P && P.g] || meta.stat_columns.WR || []);
  const usage = { ...meta.usage, depth: "% snaps" };
  return {
    sport: "nfl",
    league: "NFL",
    store: "nfl.",
    positions: meta.positions,
    defCats: meta.def_cats.map(k => [k, meta.categories[k]]),
    parlayCats: meta.parlay_cats,
    posCats: meta.pos_cats,
    usage,
    paceLabel: meta.pace_label,
    injurySource: "NFL injury report",
    hasLineups: false,
    seasonCols: P => [{ l: "GP", gp: true }, { l: usage.label, avg: usage.field },
      ...cols(P).map(([l, f]) => ({ l, avg: f }))],
    boxCols: P => [{ l: usage.label, f: usage.field },
      ...cols(P).map(([l, f]) => ({ l, f }))],
  };
}
