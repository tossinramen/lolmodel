"""Shared settings for the NFL board. Edit SEASONS to pull more or less history."""
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
CACHE_DIR = DATA_DIR / "cache"
BOARD_JSON = ROOT.parent / "lol-site" / "public" / "nfl_board.json"

ET = ZoneInfo("America/New_York")

SEASONS = [2024, 2025, 2026]
CURRENT_SEASON = SEASONS[-1]
SEASON_TYPES = ["REG", "POST"]

LOOKAHEAD_DAYS = 7

DEF_MIN_CURRENT_GAMES = 4

SKILL_POSITIONS = ["QB", "RB", "WR", "TE", "FB"]
POS_GROUP = {"QB": "QB", "RB": "RB", "FB": "RB", "WR": "WR", "TE": "TE"}
POSITIONS = ["QB", "RB", "WR", "TE"]

NFLVERSE = "https://github.com/nflverse/nflverse-data/releases/download"
SCHEDULE_CSV = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"

STAT_FIELDS = ["snap", "cmp", "att", "pyd", "ptd", "int",
               "car", "ryd", "rtd", "rec", "tgt", "reyd", "retd"]
STAT_SOURCE = {
    "cmp": "completions", "att": "attempts", "pyd": "passing_yards",
    "ptd": "passing_tds", "int": "passing_interceptions", "car": "carries",
    "ryd": "rushing_yards", "rtd": "rushing_tds", "rec": "receptions",
    "tgt": "targets", "reyd": "receiving_yards", "retd": "receiving_tds",
}

CATEGORIES = {
    "pyd":  ("Passing Yards", ["pyd"]),
    "ptd":  ("Passing TDs", ["ptd"]),
    "cmp":  ("Completions", ["cmp"]),
    "att":  ("Pass Attempts", ["att"]),
    "int":  ("Interceptions", ["int"]),
    "ryd":  ("Rushing Yards", ["ryd"]),
    "car":  ("Rush Attempts", ["car"]),
    "rec":  ("Receptions", ["rec"]),
    "reyd": ("Receiving Yards", ["reyd"]),
    "tgt":  ("Targets", ["tgt"]),
    "rry":  ("Rush + Rec Yards", ["ryd", "reyd"]),
    "pry":  ("Pass + Rush Yards", ["pyd", "ryd"]),
    "td":   ("Anytime TD", ["rtd", "retd"]),
}

POS_CATS = {
    "QB": ["pyd", "ptd", "cmp", "att", "int", "ryd", "car", "pry", "td"],
    "RB": ["ryd", "car", "rec", "reyd", "tgt", "rry", "td"],
    "WR": ["rec", "reyd", "tgt", "rry", "td"],
    "TE": ["rec", "reyd", "tgt", "rry", "td"],
}
PARLAY_CATS = ["pyd", "ptd", "ryd", "rec", "reyd", "rry", "td"]
DEF_CATS = ["pyd", "ptd", "int", "cmp", "att", "ryd", "car", "rec", "reyd", "tgt", "rry", "td"]

_QB = [("CMP", "cmp"), ("ATT", "att"), ("PYD", "pyd"), ("PTD", "ptd"), ("INT", "int"),
       ("CAR", "car"), ("RYD", "ryd"), ("RTD", "rtd")]
_RB = [("CAR", "car"), ("RYD", "ryd"), ("RTD", "rtd"), ("TGT", "tgt"), ("REC", "rec"),
       ("REYD", "reyd"), ("RETD", "retd")]
_REC = [("TGT", "tgt"), ("REC", "rec"), ("REYD", "reyd"), ("RETD", "retd"),
        ("CAR", "car"), ("RYD", "ryd")]
STAT_COLUMNS = {"QB": _QB, "RB": _RB, "WR": _REC, "TE": _REC}

NAME_ALIASES = {"zonovan knight": "bam knight"}

TEAMS = {
    "Arizona Cardinals": "ARI", "Atlanta Falcons": "ATL", "Baltimore Ravens": "BAL",
    "Buffalo Bills": "BUF", "Carolina Panthers": "CAR", "Chicago Bears": "CHI",
    "Cincinnati Bengals": "CIN", "Cleveland Browns": "CLE", "Dallas Cowboys": "DAL",
    "Denver Broncos": "DEN", "Detroit Lions": "DET", "Green Bay Packers": "GB",
    "Houston Texans": "HOU", "Indianapolis Colts": "IND", "Jacksonville Jaguars": "JAX",
    "Kansas City Chiefs": "KC", "Las Vegas Raiders": "LV", "Los Angeles Chargers": "LAC",
    "Los Angeles Rams": "LA", "Miami Dolphins": "MIA", "Minnesota Vikings": "MIN",
    "New England Patriots": "NE", "New Orleans Saints": "NO", "New York Giants": "NYG",
    "New York Jets": "NYJ", "Philadelphia Eagles": "PHI", "Pittsburgh Steelers": "PIT",
    "San Francisco 49ers": "SF", "Seattle Seahawks": "SEA", "Tampa Bay Buccaneers": "TB",
    "Tennessee Titans": "TEN", "Washington Commanders": "WAS",
}
CODE_FIX = {"LAR": "LA", "JAC": "JAX", "WSH": "WAS", "LVR": "LV", "OAK": "LV", "SD": "LAC",
            "STL": "LA", "GNB": "GB", "KAN": "KC", "NWE": "NE", "NOR": "NO", "SFO": "SF",
            "TAM": "TB"}


def team_code(code):
    return CODE_FIX.get(code, code)
