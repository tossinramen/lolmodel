"""Fold the lolalytics scrape into a small artifact serve.py can ship.

`data/` is excluded from the Vercel deploy, so the raw 780KB scrape in
data/lolalytics_matchups.json cannot be read at request time. This writes the
part the site actually shows - the same-lane matchup win rate and its sample
size - into model/artifacts/lola_matchups.json (~200KB).

Keys are lane-aware ("ahri|zed|mid"): subject champion, enemy champion, role.
The value is [winRate, games], winRate being the subject's win rate in that
matchup. Champion names go through the same norm()/ALIASES mapping the model
uses, so "Wukong" lands on "monkeyking" exactly like the pro tables do.

This feeds the DISPLAY only. The counter_score feature was measured against
this source on the 2025 dev year and did not improve the model (AUC 0.7036 vs
0.7025 base vs 0.7026 with the feature removed entirely - all noise), so the
trained model still uses data/champion_counters.csv and does not need a
retrain when this file is rebuilt.

Run:  python scripts/build_lolalytics_artifact.py
"""
import json
import os
import sys

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(BASE, "model"))
from train_model import norm  # same champion-name normalisation as the model

SRC = os.path.join(BASE, "data", "lolalytics_matchups.json")
OUT = os.path.join(BASE, "model", "artifacts", "lola_matchups.json")

LANE2ROLE = {"top": "top", "jungle": "jng", "middle": "mid",
             "bottom": "bot", "support": "sup"}
MIN_GAMES = 100   # lolalytics' own floor; restated so a looser scrape can't leak in


def build(blob):
    """Collapse both scraped directions of each matchup into one canonical row.

    lolalytics reports "A vs B" on A's page and "B vs A" on B's, sampled
    independently, so the two rarely sum to exactly 100% (Wukong/Sejuani came
    back 48.41 and 54.49). Storing one direction per pair and averaging the two
    readings keeps the site from showing both laners as favoured, and pools the
    evidence. The key is the alphabetically-first champion; serve.py flips it
    for the other side. Games is the max, not the sum - both pages are counting
    the same games from opposite ends.
    """
    seen, skipped = {}, 0
    for pair, v in blob.get("pairs", {}).items():
        if "error" in v:
            continue
        subj_slug, _, lane = pair.partition("|")
        role, subj = LANE2ROLE.get(lane), norm(subj_slug)
        if not role or not subj:
            skipped += 1
            continue
        for r in v.get("rows", []):
            enemy = norm(r["champion"])
            if not enemy or enemy == subj or r["games"] < MIN_GAMES:
                continue
            wr, games = r["winRate"] / 100.0, int(r["games"])
            if subj <= enemy:
                key, val = f"{subj}|{enemy}|{role}", wr
            else:
                key, val = f"{enemy}|{subj}|{role}", 1.0 - wr
            acc = seen.setdefault(key, [[], 0])
            acc[0].append(val)
            acc[1] = max(acc[1], games)

    pairs = {k: [round(sum(v[0]) / len(v[0]), 4), v[1]]
             for k, v in seen.items()}
    both = sum(1 for v in seen.values() if len(v[0]) > 1)
    print(f"  {len(pairs)} matchups ({both} seen from both sides, "
          f"{len(pairs) - both} from one)")
    return pairs, skipped


def main():
    if not os.path.exists(SRC):
        sys.exit(f"missing {SRC} - run scripts/lolalytics_scraper.py first")
    with open(SRC, encoding="utf-8") as fh:
        blob = json.load(fh)

    rows = blob.get("pairs", {})
    with_data = sum(1 for v in rows.values() if "error" not in v)
    print(f"source: patch {blob.get('patch')} {blob.get('tier')} "
          f"scraped {blob.get('scraped_at')}")
    print(f"  {len(rows)} champion-lane pairs attempted, "
          f"{with_data} with matchup rows")

    pairs, skipped = build(blob)
    if skipped:
        print(f"  WARNING: {skipped} pairs had an unmappable lane/champion")
    if not pairs:
        sys.exit("no matchups survived the filters - refusing to write")

    out = {"patch": blob.get("patch"), "tier": blob.get("tier"),
           "scraped_at": blob.get("scraped_at"), "minGames": MIN_GAMES,
           "pairs": pairs}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, OUT)
    print(f"wrote {OUT}")
    print(f"  {len(pairs)} lane matchups, "
          f"{os.path.getsize(OUT) / 1024:.0f}KB")


if __name__ == "__main__":
    main()
