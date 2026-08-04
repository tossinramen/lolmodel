"""Validate point-in-time feature construction for the LoL training model.

Run from repo root:
    python3 tests/validate_feature_leakage.py
"""

import os
import sys

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "model"))

from train_model import FEATURES, build_features  # noqa: E402


ROLES = ["top", "jng", "mid", "bot", "sup"]
BLUE_CHAMPS = ["aatrox", "vi", "ahri", "jinx", "lulu"]
RED_CHAMPS_A = ["garen", "xinzhao", "orianna", "sivir", "braum"]
RED_CHAMPS_B = ["ksante", "diana", "galio", "zeri", "rell"]


def make_game(gameid, date, patch, red_champs, blue_win=1, date_source="cleaned"):
    blue = {}
    red = {}
    for i, role in enumerate(ROLES):
        blue[role] = {"champ": BLUE_CHAMPS[i], "player": f"alpha_{role}"}
        red[role] = {"champ": red_champs[i], "player": f"beta_{role}"}
    return {
        "gameid": gameid,
        "year": 2026,
        "patch": patch,
        "league": "LCK",
        "game": 1,
        "date": pd.Timestamp(date),
        "date_source": date_source,
        "blue": blue,
        "red": red,
        "blue_team": "Alpha",
        "red_team": "Beta",
        "blue_win": blue_win,
    }


def feature_row(X, row):
    return dict(zip(FEATURES, X[row]))


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def main():
    t0 = "2026-01-01 12:00:00"
    t1 = "2026-01-01 13:00:00"
    t2 = "2026-01-02 00:00:00"
    games = [
        make_game("same_time_a", t0, "16.01", RED_CHAMPS_A),
        make_game("same_time_b", t0, "16.02", RED_CHAMPS_B),
        make_game("later_c", t1, "16.02", RED_CHAMPS_B),
        make_game("fallback_a", t2, "16.02", RED_CHAMPS_B,
                  date_source="fallback"),
        make_game("fallback_b", t2, "16.02", RED_CHAMPS_B,
                  date_source="fallback"),
    ]

    X, y, snapshots, audit = build_features(
        games, counters={}, region_aware=True, return_audit=True)
    require(audit["status"] == "PASS", f"leakage audit failed: {audit}")
    require(audit["fallback_games"] == 2, "fallback games were not audited")
    require(audit["same_timestamp_groups"] == 1,
            "same-timestamp batch was not detected")
    for label in (
        "same_timestamp_batching", "fallback_dates", "rosters",
        "team_elo", "player_elo", "champion_experience", "comfort",
        "form", "h2h", "patch_champion_wr", "patch_presence_trend",
        "league_patch_adjustment",
    ):
        require(audit["labels"][label] == "PASS", f"{label} did not pass")

    same_time = feature_row(X, 1)
    for name, value in same_time.items():
        require(abs(value) < 1e-12,
                f"{name} leaked across identical timestamp batch: {value}")

    later = feature_row(X, 2)
    require(later["champ_wr_diff"] > 0.0,
            "later champion win rate did not use prior games")
    require(later["patch_champ_wr_diff"] > 0.0,
            "later patch champion win rate did not use prior same-patch games")
    require(not np.isclose(later["patch_presence_trend_diff"], 0.0),
            "later patch presence trend did not use prior pick history")
    require(later["league_patch_champ_wr_diff"] > 0.0,
            "later league-patch adjustment did not use prior games")
    require(later["comfort_diff"] > 0.0,
            "later player comfort did not use prior games")
    require(later["pelo_diff"] > 0.0,
            "later player Elo did not use prior games")
    require(later["form_diff"] > 0.0,
            "later form did not use prior games")
    require(later["h2h_diff"] > 0.0,
            "later h2h did not use prior games")
    require(later["champ_exp_diff"] > 0.0,
            "later champion experience did not use prior games")
    require(snapshots["leakage_audit"]["status"] == "PASS",
            "snapshot audit summary is not passing")

    print("feature leakage validation: PASS")


if __name__ == "__main__":
    main()
