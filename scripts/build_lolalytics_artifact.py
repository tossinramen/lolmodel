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
      python scripts/build_lolalytics_artifact.py --raw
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


def collect(blob):
    """Every scraped row verbatim: (subject, enemy, role) -> (wr, games).

    `wr` is the SUBJECT's win rate, straight off that champion's own page.
    """
    directed, skipped = {}, 0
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
            directed[(subj, enemy, role)] = (r["winRate"] / 100.0,
                                             int(r["games"]))
    return directed, skipped


def build(blob, raw=False):
    """Project the scrape into the artifact the site reads.

    lolalytics' two pages for a matchup disagree and do not sum to 100% - on
    patch 16.19 Wukong's page has Wukong 54.06% vs Lee Sin while Lee Sin's has
    Lee Sin 50.95% vs Wukong, i.e. both laners "winning". Two modes:

      default   Of the two readings, keep whichever is FURTHER from 50% and
                mirror it onto the other side, so the pair sums to 100 and the
                displayed number is the more decisive of the two. Picking the
                wider of two noisy estimates does overstate how lopsided a
                matchup is, which is the accepted trade for a clearer read.
      --raw     Keep each direction exactly as its own page states it. Truer
                to the source, but both sides can read above 50%.
    """
    directed, skipped = collect(blob)
    if raw:
        pairs = {f"{s}|{e}|{r}": [round(wr, 4), g]
                 for (s, e, r), (wr, g) in directed.items()}
        print(f"  {len(pairs)} directed matchups (raw, per-page values)")
        return pairs, skipped

    pairs, flipped = {}, 0
    for (subj, enemy, role), (wr, games) in directed.items():
        cand = [(wr, games)]
        rev = directed.get((enemy, subj, role))
        if rev is not None:
            cand.append((1.0 - rev[0], rev[1]))
        best = max(cand, key=lambda t: abs(t[0] - 0.5))
        if best is not cand[0]:
            flipped += 1
        pairs[f"{subj}|{enemy}|{role}"] = [round(best[0], 4), best[1]]

    both = sum(1 for (s, e, r) in directed if (e, s, r) in directed)
    print(f"  {len(pairs)} directed matchups ({both} with both directions; "
          f"{flipped} took the opponent's page as the wider reading)")
    return pairs, skipped


def main():
    raw = "--raw" in sys.argv[1:]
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

    pairs, skipped = build(blob, raw=raw)
    if skipped:
        print(f"  WARNING: {skipped} pairs had an unmappable lane/champion")
    if not pairs:
        sys.exit("no matchups survived the filters - refusing to write")

    out = {"patch": blob.get("patch"), "tier": blob.get("tier"),
           "scraped_at": blob.get("scraped_at"), "minGames": MIN_GAMES,
           "mode": "raw" if raw else "widest", "pairs": pairs}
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
