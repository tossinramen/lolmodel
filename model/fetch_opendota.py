import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import pandas as pd
import requests

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
DATA_DIR = os.path.join(ROOT_DIR, "dota-data")
MATCH_FILE = os.path.join(DATA_DIR, "massive_pro_dataset.csv")
CKPT_FILE = os.path.join(DATA_DIR, "match_details.jsonl")

API = "https://api.opendota.com/api"
# KEY UPDATED HERE
KEY = "de121c0e-4894-458e-9654-a999c7fbb12c"
WORKERS = 8 if KEY else 1       
SLEEP = 0.05 if KEY else 1.1   


def validate_key():
    """OpenDota 400s every request if api_key is invalid - detect that up
    front and fall back to keyless free tier instead of crashing."""
    global KEY, WORKERS, SLEEP
    if not KEY:
        return
    r = requests.get(f"{API}/heroes", params={"api_key": KEY}, timeout=30)
    if r.status_code == 400:
        print("WARNING: OpenDota API key is INVALID (expired/revoked). "
              "Falling back to keyless free tier (~60 req/min).\n"
              "Get a new key at https://www.opendota.com/api-keys to "
              "speed this up.")
        KEY = ""
        WORKERS = 1
        SLEEP = 1.05

_tl = threading.local()
_write_lock = threading.Lock()


def get_session():
    if not hasattr(_tl, "s"):
        _tl.s = requests.Session()
    return _tl.s


def call(path, params=None):
    params = dict(params or {})
    if KEY:
        params["api_key"] = KEY
    for attempt in range(6):
        try:
            r = get_session().get(f"{API}{path}", params=params, timeout=60)
        except requests.RequestException:
            time.sleep(3 * (attempt + 1))
            continue
        if r.status_code == 200:
            time.sleep(SLEEP)
            return r.json()
        if r.status_code == 429:
            time.sleep(5 * (attempt + 1))
            continue
        if r.status_code in (404, 500):
            return None
        r.raise_for_status()
    return None


def fetch_match(mid):
    d = call(f"/matches/{mid}")
    if not d or "match_id" not in d:
        return {"match_id": mid, "ok": False}
    return {
        "match_id": int(d["match_id"]),
        "ok": True,
        "start_time": d.get("start_time"),
        "patch": d.get("patch"),
        "players": [
            {"hero_id": p.get("hero_id"),
             "account_id": p.get("account_id")}
            for p in (d.get("players") or [])
        ],
    }


def main():
    validate_key()
    df = pd.read_csv(MATCH_FILE,
                     usecols=["match_id", "radiant_team", "dire_team"],
                     low_memory=False)

    df["match_id"] = df["match_id"].astype("int64")
    from dota_model import is_tier1
    t1_ids = set(df[df["radiant_team"].map(is_tier1)
                    | df["dire_team"].map(is_tier1)]["match_id"])
    ids = sorted(df["match_id"].dropna().unique().tolist())
    print(f"{len(ids)} unique match_ids ({len(t1_ids)} involve tier-1 teams)")


    done = {}
    if os.path.exists(CKPT_FILE):
        with open(CKPT_FILE, encoding="utf-8") as f:
            for line in f:
                try:
                    rec = json.loads(line)
                    done[rec["match_id"]] = rec
                except json.JSONDecodeError:
                    pass
        print(f"  checkpoint: {len(done)} matches already fetched")


    todo = [m for m in ids if m not in done]
    todo.sort(key=lambda m: (m not in t1_ids, -m))
    print(f"  fetching {len(todo)} matches with {WORKERS} workers "
          f"(~{len(todo)*(SLEEP+0.15)/max(WORKERS,1)/60:.0f} min) "
          f"- tier-1 first")

    ckpt = open(CKPT_FILE, "a", encoding="utf-8")
    n_done = 0
    try:
        ex = ThreadPoolExecutor(max_workers=WORKERS)
        try:
            futures = {ex.submit(fetch_match, m): m for m in todo}
            for fut in as_completed(futures):
                rec = fut.result()
                with _write_lock:
                    ckpt.write(json.dumps(rec) + "\n")
                    done[rec["match_id"]] = rec
                    n_done += 1
                    if n_done % 250 == 0:
                        ckpt.flush()
                        print(f"  {n_done}/{len(todo)} fetched", flush=True)
        except KeyboardInterrupt:
            print("interrupted - assembling partial outputs (re-run to "
                  "resume)")
            ex.shutdown(wait=False, cancel_futures=True)
        else:
            ex.shutdown()
    finally:
        ckpt.close()


    meta_rows, player_rows, failed = [], [], 0
    for mid in ids:
        rec = done.get(mid)
        if not rec or not rec.get("ok"):
            failed += 1
            continue
        meta_rows.append({"match_id": mid,
                          "start_time": rec.get("start_time"),
                          "patch": rec.get("patch")})
        for p in rec.get("players", []):
            if p.get("hero_id"):
                player_rows.append({"match_id": mid,
                                    "hero_id": p["hero_id"],
                                    "account_id": p.get("account_id")})

    pd.DataFrame(meta_rows).to_csv(
        os.path.join(DATA_DIR, "match_meta.csv"), index=False)
    pd.DataFrame(player_rows).to_csv(
        os.path.join(DATA_DIR, "players_meta.csv"), index=False)
    print(f"wrote match_meta.csv ({len(meta_rows)}) and "
          f"players_meta.csv ({len(player_rows)})"
          + (f" | {failed} matches unavailable" if failed else ""))


    sq_path = os.path.join(DATA_DIR, "soloq_matchups.json")
    if os.path.exists(sq_path) and os.path.getsize(sq_path) > 1000:
        print("soloq_matchups.json already present - skipping (delete it to refetch)")
        return
    heroes = call("/heroes")
    matchups = {}
    for i, h in enumerate(heroes):
        rows = call(f"/heroes/{h['id']}/matchups") or []
        matchups[str(h["id"])] = {str(r["hero_id"]):
                                  [r["wins"], r["games_played"]]
                                  for r in rows}
        if (i + 1) % 20 == 0:
            print(f"  matchups {i+1}/{len(heroes)}")

    with open(os.path.join(DATA_DIR, "soloq_matchups.json"), "w") as f:
        json.dump(matchups, f)
    print(f"wrote soloq_matchups.json ({len(matchups)} heroes)")
    print("\nDone. Now run: python dota_model_v2.py")


if __name__ == "__main__":
    if not KEY:
        print("WARNING: no OPENDOTA_KEY set -> free tier, single-threaded, "
              "will take many hours for 15k matches.\n"
              "Set the env var and re-run (progress is checkpointed).")
    main()