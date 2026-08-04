import os
import sys

import pandas as pd

ROOT = os.path.dirname(os.path.dirname(__file__))
sys.path.insert(0, os.path.join(ROOT, "scripts"))

from download_oracles_elixir import validate_csv_bytes  # noqa: E402


def valid_csv_bytes():
    rows = []
    base = {
        "gameid": "g1", "league": "LCK", "year": 2026,
        "date": "2026-08-01", "patch": "16.14", "side": "",
        "position": "", "playername": "", "teamname": "", "champion": "",
        "result": 1,
    }
    team = dict(base, participantid=100, side="Blue", position="team",
                teamname="T1")
    rows.append(team)
    roles = ["top", "jng", "mid", "bot", "sup"] * 2
    sides = ["Blue"] * 5 + ["Red"] * 5
    for i in range(1, 11):
        rows.append(dict(base, participantid=i, side=sides[i - 1],
                         position=roles[i - 1], playername=f"p{i}",
                         teamname="T1" if i <= 5 else "Gen.G",
                         champion=f"Champ{i}", result=1 if i <= 5 else 0))
    return pd.DataFrame(rows).to_csv(index=False).encode("utf-8")


def test_valid_csv_passes():
    _, stats = validate_csv_bytes(valid_csv_bytes())
    assert stats["rows"] == 11
    assert stats["games"] == 1
    assert stats["latest_patch"] == "16.14"


def test_html_fails():
    try:
        validate_csv_bytes(b"<!doctype html><html>Sign in</html>")
    except ValueError as e:
        assert "HTML" in str(e) or "CSV" in str(e)
    else:
        raise AssertionError("HTML payload should fail validation")


def test_missing_required_column_fails():
    data = valid_csv_bytes().decode("utf-8").replace("champion,", "")
    try:
        validate_csv_bytes(data.encode("utf-8"))
    except ValueError as e:
        assert "missing required columns" in str(e)
    else:
        raise AssertionError("missing column should fail validation")
