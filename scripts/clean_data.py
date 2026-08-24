import argparse
import os
import tempfile

import pandas as pd

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__)) if "__file__" in locals() else os.getcwd()
BASE_DIR = os.path.dirname(SCRIPT_DIR) 

UNPROCESSED_DIR = os.path.join(BASE_DIR, "unprocessed_data")
DATA_DIR = os.path.join(BASE_DIR, "data")

YEARS = ["2026"]

# Older seasons are cleaned into data/history/ rather than data/ on purpose:
# train_model.load_matches() globs data/lol_data_*.csv, so dropping 2014-2022
# alongside the current files would silently pull nine extra years into model
# training. history/ keeps them available to the player-champion index without
# touching the model's input set.
HISTORY_YEARS = ["2014", "2015", "2016", "2017", "2018",
                 "2019", "2020", "2021", "2022"]

COLUMNS_TO_KEEP = [
    "gameid", "league", "year", "split", "playoffs", "date", "game", "patch", "participantid", "side", "position",
    "playername", "teamname", "champion", "pick1", "pick2", "pick3", "pick4", "pick5", 
    "gamelength", "result", "kills", "deaths", "assists", "teamkills", "teamdeaths", 
    "team kpm", "ckpm", "firstdragon", "dragons", "elders", "firstherald", 
    "heralds", "firstbaron", "barons", "inhibitors", "damagetochampions", "dpm", 
    "damageshare", "totalgold", "earnedgold", "earned gpm", "earnedgoldshare", 
    "goldspent", "gspd", "gpr", "total cs", "minionkills", "cspm", 
    "goldat10", "xpat10", "csat10", "golddiffat10", "xpdiffat10", "csdiffat10", 
    "killsat10", "assistsat10", "deathsat10", 
    "goldat15", "xpat15", "csat15", "golddiffat15", "xpdiffat15", "csdiffat15", 
    "killsat15", "assistsat15", "deathsat15", 
    "goldat20", "xpat20", "csat20", "golddiffat20", "xpdiffat20", "csdiffat20", 
    "killsat20", "assistsat20", "deathsat20", 
    "goldat25", "xpat25", "csat25", "golddiffat25", "xpdiffat25", "csdiffat25", 
    "killsat25", "assistsat25", "deathsat25"
]

# Leagues to drop entirely (case-insensitive match on the `league` column).
# KeSPA Cup was excluded while it was live, because mixed-tier preseason
# rosters polluted the current-roster export the site's dropdown uses. The cup
# is over, so those games are back in (61 of them, all in 2026 - no other
# season in the OraclesElixir data carries a "KeSPA Cup" league label).
EXCLUDE_LEAGUES = set()

REQUIRED_RAW_COLUMNS = {
    "gameid", "participantid", "league", "year", "date", "patch", "side",
    "position", "playername", "teamname", "champion", "result",
}


def atomic_to_csv(df, output_path):
    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=f".{os.path.basename(output_path)}.",
                                    suffix=".tmp",
                                    dir=os.path.dirname(output_path))
    os.close(fd)
    try:
        df.to_csv(tmp_path, index=False)
        os.replace(tmp_path, output_path)
    finally:
        if os.path.exists(tmp_path):
            os.unlink(tmp_path)


def validate_cleaned(final_df, output_path):
    if final_df.empty:
        raise ValueError(f"{output_path} would contain zero games")
    if final_df["gameid"].duplicated().any():
        dupes = final_df.loc[final_df["gameid"].duplicated(), "gameid"].head(5).tolist()
        raise ValueError(f"cleaned output has duplicate gameid rows: {dupes}")
    if "date" in final_df and final_df["date"].isna().any():
        missing = int(final_df["date"].isna().sum())
        raise ValueError(f"cleaned output has {missing} games with missing date")
    missing_cols = []
    for i in range(1, 11):
        for suffix in ("champion", "playername", "teamname", "result"):
            col = f"player{i}_{suffix}"
            if col not in final_df.columns:
                missing_cols.append(col)
    if missing_cols:
        raise ValueError("cleaned output missing expected columns: "
                         + ", ".join(missing_cols[:20]))

def clean_and_flatten(years=None, out_dir=None):

    years = years or YEARS
    out_dir = out_dir or DATA_DIR
    if not os.path.exists(out_dir):
        os.makedirs(out_dir)

    for year in years:
        filename = f"lol_data_{year}_unprocessed.csv"
        input_path = os.path.join(UNPROCESSED_DIR, filename)
        output_filename = f"lol_data_{year}_cleaned.csv"
        output_path = os.path.join(out_dir, output_filename)

        if not os.path.exists(input_path):
            print(f"Skipping {filename}: File not found in unprocessed_data.")
            continue   
        
        print(f"Loading {filename}...")
        df = pd.read_csv(input_path, low_memory=False)
        raw_rows = len(df)
        raw_games = df["gameid"].nunique() if "gameid" in df else 0
        missing_raw = sorted(REQUIRED_RAW_COLUMNS - set(df.columns))
        if missing_raw:
            raise ValueError(f"{input_path} missing required columns: "
                             + ", ".join(missing_raw))
        
        cols = [c for c in COLUMNS_TO_KEEP if c in df.columns]
        df = df[cols]

        game_meta_cols = ["gameid", "league", "year", "split", "playoffs",
                          "date", "game", "patch", "gamelength"]
        valid_meta_cols = [c for c in game_meta_cols if c in df.columns]
        game_metadata = df[df["participantid"] == 100][valid_meta_cols].drop_duplicates(subset=["gameid"])
        if game_metadata.empty:
            raise ValueError(f"{input_path} has no participantid=100 team rows")

        players_df = df[df["participantid"].isin(range(1, 11))].copy()
        if players_df.empty:
            raise ValueError(f"{input_path} has no player participant rows")

        opp_cols = [c for c in players_df.columns if str(c).startswith("opp_")]
        meta_cols_to_drop = [c for c in valid_meta_cols if c != "gameid"]
        players_df = players_df.drop(columns=opp_cols + meta_cols_to_drop, errors='ignore')

        players_df = players_df.drop_duplicates(subset=["gameid", "participantid"],
                                                keep="last")
        player_pivot = players_df.pivot(index="gameid", columns="participantid")

        
        player_pivot = player_pivot.swaplevel(axis=1).sort_index(axis=1)
        
       
        player_pivot.columns = [f"player{col[0]}_{col[1]}" for col in player_pivot.columns]
        player_pivot = player_pivot.reset_index()

        final_df = pd.merge(game_metadata, player_pivot, on="gameid", how="left")

        if "league" in final_df.columns and EXCLUDE_LEAGUES:
            before = len(final_df)
            keep = ~final_df["league"].astype(str).str.strip().str.lower().isin(EXCLUDE_LEAGUES)
            final_df = final_df[keep]
            dropped = before - len(final_df)
            if dropped:
                print(f"  excluded {dropped} games from leagues {sorted(EXCLUDE_LEAGUES)}")

        final_df = final_df.dropna(axis=1, how="all")

        
        final_df = final_df.convert_dtypes()
        validate_cleaned(final_df, output_path)

        atomic_to_csv(final_df, output_path)
        print(
            f"Success! raw_rows={raw_rows} raw_games={raw_games} "
            f"cleaned_games={len(final_df)} output={output_path}\n"
        )

def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--years", nargs="+", metavar="YYYY",
                    help="seasons to clean (default: %s)" % " ".join(YEARS))
    ap.add_argument("--out-dir", help="output directory (default: data/)")
    ap.add_argument("--history", action="store_true",
                    help="clean %s -> data/history/"
                         % ", ".join(HISTORY_YEARS))
    a = ap.parse_args()
    if a.history:
        clean_and_flatten(HISTORY_YEARS, os.path.join(DATA_DIR, "history"))
        return
    clean_and_flatten(a.years, a.out_dir)


if __name__ == "__main__":
    main()
