"""Download and validate the daily Oracle's Elixir LoL data CSV.

The Google Drive viewer often returns HTML instead of file bytes. This script
detects that before replacing the tracked raw CSV used by the cleaner.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import os
import re
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

import pandas as pd

FILE_ID = "1hnpbrUpBMS1TZI7IovfpKeZfWJH1Aptm"
# drive.usercontent.google.com + confirm=t is what Drive's "Download anyway"
# button uses; it serves large files directly. The legacy
# drive.google.com/uc?export=download endpoint now returns the virus-scan
# interstitial for this file (>40MB) and its confirm token is no longer in the
# response body, so it can never recover on its own. Keep the legacy URL only
# as a fallback for small files / other ids.
DOWNLOAD_URL = ("https://drive.usercontent.google.com/download"
                "?id={file_id}&export=download&confirm=t")
LEGACY_DOWNLOAD_URL = "https://drive.google.com/uc?export=download&id={file_id}"
SCRIPT_DIR = Path(__file__).resolve().parent
BASE_DIR = SCRIPT_DIR.parent
DEFAULT_OUTPUT = BASE_DIR / "unprocessed_data" / "lol_data_2026_unprocessed.csv"
# NOTE: keep this separate from .github/state/last_patch.txt, which patch-watch.yml
# owns for the Data Dragon client version. Writing both to one file makes
# patch-watch see a changed value every day and open a bogus "new patch" issue.
STATE_PATH = BASE_DIR / ".github" / "state" / "last_data.txt"

CORE_COLUMNS = {
    "gameid", "league", "year", "date", "patch", "participantid", "side",
    "position", "playername", "teamname", "champion", "result",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def looks_like_html(data: bytes) -> bool:
    head = data[:2048].lstrip().lower()
    return (
        head.startswith(b"<!doctype html")
        or head.startswith(b"<html")
        or b"accounts.google.com" in head
        or b"drive.google.com" in head and b"<form" in head
    )


def parse_confirm_token(data: bytes) -> str | None:
    text = data[:200000].decode("utf-8", errors="ignore")
    m = re.search(r"confirm=([0-9A-Za-z_-]+)", text)
    return m.group(1) if m else None


def fetch_drive_file(file_id: str = FILE_ID) -> bytes:
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor())
    url = DOWNLOAD_URL.format(file_id=urllib.parse.quote(file_id))
    req = urllib.request.Request(url, headers={"User-Agent": "tahmodel-ci"})
    with opener.open(req, timeout=60) as r:
        data = r.read()
    if not looks_like_html(data):
        return data

    # Still an interstitial: retry the legacy endpoint, following its confirm
    # token if one is present in the form.
    legacy = LEGACY_DOWNLOAD_URL.format(file_id=urllib.parse.quote(file_id))
    req = urllib.request.Request(legacy, headers={"User-Agent": "tahmodel-ci"})
    with opener.open(req, timeout=60) as r:
        data = r.read()
    token = parse_confirm_token(data)
    if token and looks_like_html(data):
        confirmed = f"{legacy}&confirm={urllib.parse.quote(token)}"
        req = urllib.request.Request(confirmed, headers={"User-Agent": "tahmodel-ci"})
        with opener.open(req, timeout=60) as r:
            data = r.read()
    return data


def normalize_csv_bytes(data: bytes) -> bytes:
    """Normalize Drive CSV bytes for stable git diffs."""
    return data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")


def _read_csv_bytes(data: bytes) -> pd.DataFrame:
    if looks_like_html(data):
        # Drive rate-limits popular public files ("quota exceeded"). That is a
        # transient, Google-side condition - not a broken link or bad file id -
        # and it clears on its own, so say so plainly instead of blaming the CSV.
        if b"Quota exceeded" in data[:2048]:
            raise ValueError(
                "Google Drive download quota exceeded for this file - it is "
                "rate-limited right now, not broken. It normally clears within "
                "24h; the existing raw CSV was left untouched.")
        raise ValueError("download returned HTML/sign-in page, not CSV bytes")
    sample = data[:4096].decode("utf-8-sig", errors="replace")
    if "<html" in sample.lower() or "<!doctype" in sample.lower():
        raise ValueError("download appears to be HTML, not CSV")
    try:
        dialect = csv.Sniffer().sniff(sample)
        sep = dialect.delimiter
    except csv.Error:
        sep = ","
    try:
        return pd.read_csv(io.BytesIO(data), sep=sep, low_memory=False)
    except Exception as e:
        raise ValueError(f"downloaded file could not be parsed as CSV: {e}") from e


def _max_date(df: pd.DataFrame) -> str:
    dates = pd.to_datetime(df.get("date"), errors="coerce")
    if dates.notna().any():
        return str(dates.max())
    return ""


def _latest_patch(df: pd.DataFrame) -> str:
    patches = df.get("patch")
    if patches is None:
        return ""
    vals = patches.dropna().astype(str).str.strip()
    vals = vals[vals.ne("")]
    return vals.iloc[-1] if len(vals) else ""


def validate_csv_bytes(data: bytes) -> tuple[pd.DataFrame, dict]:
    df = _read_csv_bytes(data)
    missing = sorted(CORE_COLUMNS - set(df.columns))
    if missing:
        raise ValueError(f"downloaded CSV missing required columns: {', '.join(missing)}")
    years = pd.to_numeric(df["year"], errors="coerce")
    if not (years == 2026).any():
        raise ValueError("downloaded CSV does not contain year 2026 rows")
    pids = set(pd.to_numeric(df["participantid"], errors="coerce").dropna().astype(int))
    required_pids = set(range(1, 11)) | {100}
    if not required_pids.issubset(pids):
        missing_pids = sorted(required_pids - pids)
        raise ValueError(f"downloaded CSV missing participant ids: {missing_pids}")
    games = df.groupby("gameid")["participantid"].nunique()
    if games.empty or games.max() < 11:
        raise ValueError("no game contains the expected player/team participant rows")
    stats = {
        "rows": int(len(df)),
        "games": int(df["gameid"].nunique()),
        "max_date": _max_date(df),
        "latest_patch": _latest_patch(df),
        "sha256": sha256_bytes(data),
    }
    return df, stats


def read_existing_stats(path: Path) -> dict:
    if not path.exists():
        return {"rows": 0, "games": 0, "max_date": "", "latest_patch": "", "sha256": ""}
    data = path.read_bytes()
    df = pd.read_csv(path, low_memory=False)
    return {
        "rows": int(len(df)),
        "games": int(df["gameid"].nunique()) if "gameid" in df else 0,
        "max_date": _max_date(df),
        "latest_patch": _latest_patch(df),
        "sha256": sha256_bytes(data),
    }


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp",
                                   dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp_name, path)
    finally:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)


def write_patch_state(stats: dict, path: Path = STATE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = f"{stats.get('latest_patch', '')}\t{stats.get('max_date', '')}\n"
    atomic_write(path, text.encode("utf-8"))


def print_stats(label: str, stats: dict) -> None:
    print(
        f"{label}: rows={stats.get('rows')} games={stats.get('games')} "
        f"max_date={stats.get('max_date') or '-'} "
        f"latest_patch={stats.get('latest_patch') or '-'} "
        f"sha256={stats.get('sha256') or '-'}"
    )


def main() -> int:
    ap = argparse.ArgumentParser(description="Download Oracle's Elixir 2026 LoL CSV")
    ap.add_argument("--file-id", default=FILE_ID)
    ap.add_argument("--output", default=str(DEFAULT_OUTPUT))
    ap.add_argument("--dry-run", action="store_true",
                    help="validate and print stats without replacing local data")
    ap.add_argument("--force-stale", action="store_true",
                    help="allow replacing with data older than the current raw CSV")
    args = ap.parse_args()

    out = Path(args.output)
    old_stats = read_existing_stats(out)
    print_stats("existing", old_stats)

    data = normalize_csv_bytes(fetch_drive_file(args.file_id))
    _, new_stats = validate_csv_bytes(data)
    print_stats("download", new_stats)

    old_date = pd.to_datetime(old_stats.get("max_date"), errors="coerce")
    new_date = pd.to_datetime(new_stats.get("max_date"), errors="coerce")
    if pd.notna(old_date) and pd.notna(new_date) and new_date < old_date and not args.force_stale:
        raise SystemExit(
            f"download is older than current raw file ({new_date} < {old_date}); "
            "use --force-stale to override"
        )

    if args.dry_run:
        print("dry run: validated download; local raw CSV was not replaced")
        return 0

    atomic_write(out, data)
    write_patch_state(new_stats)
    print(f"replaced {out}")
    print(f"updated {STATE_PATH}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
