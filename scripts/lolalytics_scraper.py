"""Scrape lolalytics Master+ same-role matchup tables with pydoll.

For every (champion, lane) pair on the tier list this pulls
https://lolalytics.com/lol/<champ>/counters/?tier=master_plus&patch=<patch>&lane=<lane>
which is the "Wukong jungle vs jungle Counters" table - i.e. exactly the
matchup the draft site needs: my win rate against this enemy champion when we
are both in the same role.

The table's own column headers are:
    Name | WR vs | All Champs WR | D1 | D2 | Games
which map onto each row as:
    champion      the enemy pick, same lane                       (Name)
    winRate       MY win rate in that matchup                     (WR vs)
    allChampsWr   lolalytics' "All Champs WR" for the row         (All Champs WR)
    delta1        == winRate - allChampsWr, exactly               (D1)
    delta2        lolalytics' second delta                        (D2)
    games         sample size                                     (Games)

That winRate is the subject's (not the enemy's) is settled by the page blurb:
"Wukong jungle is countered most by ... Taliyah, Ivern & Rammus" names exactly
the LOWEST "WR vs" rows, so a low number means the subject is losing the lane.

Only `winRate` and `games` are trusted downstream. `allChampsWr` is NOT the
subject's own baseline - it varies from row to row on a single champion's page
(45 distinct values over Wukong's 47 rows) - and neither it nor delta2 has a
baseline that reconciles across the two pages of a matchup, so nothing should
be derived from them without re-deriving what they mean.

Beware: the two pages of one matchup DISAGREE and do not sum to 100%. On patch
16.19 Wukong's page reports Wukong 54.06% over 1,661 games while Lee Sin's
reports Lee Sin 50.95% over 1,635 games. Keep each direction as its own page
states it; averaging them yields a figure found on neither page.

Notes on why it is shaped this way:

  * The table is NOT in the server HTML. lolalytics is a Qwik app that hydrates
    it client-side, so the page has to be driven and scrolled, not fetched.
  * The `lane` query parameter is required. Without it the counters table never
    renders and the page comes back ~3.6KB with no rows.
  * Parsing happens in Python, not in injected JS: the row text contains U+0394
    (the delta sign) and escaping that through CDP's JS bridge is fragile, so
    the browser only ever hands back document.body.innerText.
  * lolalytics only lists matchups with >= 100 games, so sparse pairings are
    absent by design - that is a property of the source, not a scrape gap.
  * Cloudflare serves a JS challenge on this domain but does not block a real
    browser; pydoll passes it. If that changes the run says so and stops rather
    than writing half-empty files.

Output (resumable - every pair is flushed as it lands):
  data/lolalytics_matchups.json

Run:  python scripts/lolalytics_scraper.py
      python scripts/lolalytics_scraper.py --limit 5
      python scripts/lolalytics_scraper.py --champion wukong --lane jungle
      python scripts/lolalytics_scraper.py --patch 16.19 --refresh
"""
import argparse
import asyncio
import datetime as dt
import json
import os
import re
import sys

from pydoll.browser.chromium import Chrome
from pydoll.browser.options import ChromiumOptions

sys.stdout.reconfigure(encoding="utf-8", errors="replace")

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(BASE, "data")
OUT = os.path.join(DATA, "lolalytics_matchups.json")

TIERLIST = "https://lolalytics.com/lol/tierlist/?tier={tier}&patch={patch}&lane={lane}"
COUNTERS = ("https://lolalytics.com/lol/{champ}/counters/"
            "?tier={tier}&patch={patch}&lane={lane}")

LANES = ("top", "jungle", "middle", "bottom", "support")

# The tier list only ever renders its top 40 per lane, so it cannot be used as
# the champion roster - Data Dragon is. lolalytics' URL slug is the champion's
# display name lowercased with punctuation stripped, with these two exceptions.
DDRAGON_VERSIONS = "https://ddragon.leagueoflegends.com/api/versions.json"
DDRAGON_CHAMPS = "https://ddragon.leagueoflegends.com/cdn/{v}/data/en_US/champion.json"
SLUG_FIXES = {"nunuwillump": "nunu", "renataglasc": "renata"}

CF_MARKERS = ("just a moment", "checking your browser", "cf-challenge",
              "attention required", "enable javascript and cookies")

JS_CHAMPS = r"""
JSON.stringify([...new Set(
  [...document.querySelectorAll('a[href^="/lol/"][href*="/build/"]')]
    .map(a => (a.getAttribute('href').match(/^\/lol\/([a-z0-9]+)\/build\//) || [])[1])
    .filter(Boolean)
)])
"""

JS_TEXT = "JSON.stringify(document.body.innerText)"

# Taliyah|43.75%|VS|D1 -2.00 . D2 -8.94|45.75%|VS|112 Games
ROW_RE = re.compile(
    r"\|([^|]{2,22}?)\|([\d.]+)%\|VS\|Δ\s?1 (-?[\d.]+)\s*.\s*Δ\s?2 (-?[\d.]+)"
    r"\|([\d.]+)%\|VS\|([\d,]+) Games")
HEAD_RE = re.compile(
    r"(\w[\w' ]*?) (top|jungle|middle|mid|bottom|bot|support) vs "
    r"(top|jungle|middle|mid|bottom|bot|support) Counters", re.I)
WR_RE = re.compile(r"has a ([\d.]+)% win rate", re.I)
AVG_RE = re.compile(r"Average [^:|]*Win Rate: ([\d.]+)%", re.I)
AN_RE = re.compile(r"Champions Analysed: ([\d,]+)", re.I)
PATCH_RE = re.compile(r"Patch\|([\d.]+)")


def load_out():
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as fh:
            return json.load(fh)
    return {}


def save_out(blob):
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(blob, fh, ensure_ascii=False)
    os.replace(tmp, OUT)


def value_of(resp):
    try:
        return resp["result"]["result"]["value"]
    except Exception:
        return None


def parse_counters(text):
    flat = text.replace("\n", "|")
    out = {"lane": None, "vsLane": None, "header": {}, "rows": []}
    h = HEAD_RE.search(flat)
    if h:
        out["lane"], out["vsLane"] = h.group(2).lower(), h.group(3).lower()
    m = WR_RE.search(flat)
    if m:
        out["header"]["winRate"] = float(m.group(1))
    m = AVG_RE.search(flat)
    if m:
        out["header"]["gameAvgWr"] = float(m.group(1))
    m = PATCH_RE.search(flat)
    if m:
        out["header"]["patch"] = m.group(1)
    m = AN_RE.search(flat)
    if m:
        out["header"]["analysed"] = int(m.group(1).replace(",", ""))
    for m in ROW_RE.finditer(flat):
        out["rows"].append({
            "champion": m.group(1).strip(),
            "winRate": float(m.group(2)),
            "delta1": float(m.group(3)),
            "delta2": float(m.group(4)),
            "allChampsWr": float(m.group(5)),
            "games": int(m.group(6).replace(",", "")),
        })
    return out


async def settle(tab, scrolls=(0.35, 0.7, 1.0)):
    for frac in scrolls:
        await tab.execute_script(
            f"window.scrollTo(0, document.body.scrollHeight*{frac})")
        await asyncio.sleep(1.6)
    await asyncio.sleep(1.5)


async def check_cloudflare(tab):
    html = (await tab.page_source) or ""
    low = html.lower()
    return [m for m in CF_MARKERS if m in low]


async def scrape_pair(tab, champ, lane, tier, patch):
    await tab.go_to(COUNTERS.format(champ=champ, tier=tier, patch=patch, lane=lane))
    await asyncio.sleep(4.5)
    hit = await check_cloudflare(tab)
    if hit:
        raise RuntimeError(f"cloudflare challenge: {hit}")
    await settle(tab)
    raw = value_of(await tab.execute_script(JS_TEXT))
    if not raw:
        return None
    return parse_counters(json.loads(raw))


def ddragon_slugs():
    """Every live champion, as a lolalytics URL slug."""
    import urllib.request
    with urllib.request.urlopen(DDRAGON_VERSIONS, timeout=30) as fh:
        version = json.load(fh)[0]
    with urllib.request.urlopen(DDRAGON_CHAMPS.format(v=version), timeout=30) as fh:
        champs = json.load(fh)["data"]
    out = []
    for c in champs.values():
        slug = re.sub(r"[^a-z0-9]", "", c["name"].lower())
        out.append(SLUG_FIXES.get(slug, slug))
    return version, sorted(set(out))


def collect_pairs():
    """Every (champion, lane) pair worth trying.

    Lanes a champion never plays simply come back with no rows, which is cheap
    and self-correcting - far safer than guessing roles up front and silently
    missing a flex pick.
    """
    version, slugs = ddragon_slugs()
    print(f"  Data Dragon {version}: {len(slugs)} champions")
    return [(c, lane) for c in slugs for lane in LANES]


async def main_async(args):
    blob = {} if args.refresh else load_out()
    done = blob.get("pairs", {})
    if blob.get("patch") and blob["patch"] != args.patch:
        print(f"cached patch {blob['patch']} != {args.patch}; starting fresh")
        done = {}

    opts = ChromiumOptions()
    if not args.headful:
        opts.add_argument("--headless=new")
    for a in ("--no-sandbox", "--disable-dev-shm-usage", "--window-size=1500,2400"):
        opts.add_argument(a)

    async with Chrome(options=opts) as browser:
        tab = await browser.start()

        if args.champion:
            pairs = [(args.champion, args.lane or "jungle")]
        else:
            print("collecting (champion, lane) pairs ...")
            pairs = collect_pairs()
            champs = sorted(set(c for c, _ in pairs))
            print(f"\n{len(champs)} unique champions, "
                  f"{len(pairs)} champion-lane pairs\n")

        todo = [(c, l) for c, l in pairs if f"{c}|{l}" not in done]
        if args.limit:
            todo = todo[:args.limit]
        print(f"already cached: {len(done)}   to scrape: {len(todo)}\n")

        ok = failed = 0
        for i, (champ, lane) in enumerate(todo, 1):
            label = f"{champ.capitalize()} ({lane})"
            print(f"Scraping {label}... ({i}/{len(todo)})", end="", flush=True)
            try:
                data = await scrape_pair(tab, champ, lane, args.tier, args.patch)
                if not data or not data["rows"]:
                    print("  -> no matchups")
                    done[f"{champ}|{lane}"] = {"error": "no rows"}
                    failed += 1
                else:
                    done[f"{champ}|{lane}"] = data
                    print(f"  -> wr={data['header'].get('winRate')}% "
                          f"{len(data['rows'])} matchups")
                    ok += 1
            except Exception as exc:
                print(f"  -> ERROR {type(exc).__name__}: {exc}")
                done[f"{champ}|{lane}"] = {"error": f"{type(exc).__name__}: {exc}"}
                failed += 1
                if "cloudflare" in str(exc).lower():
                    print("!! stopping: cloudflare is challenging requests")
                    break
            save_out({"patch": args.patch, "tier": args.tier,
                      "scraped_at": dt.datetime.now(dt.timezone.utc)
                                      .strftime("%Y-%m-%d %H:%M:%S"),
                      "pairs": done})

    good = {k: v for k, v in done.items() if "error" not in v}
    print(f"\ndone: ok={ok} failed={failed}")
    print(f"wrote {OUT}")
    print(f"  champion-lane pairs with data: {len(good)}")
    print(f"  total matchup rows           : "
          f"{sum(len(v['rows']) for v in good.values())}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--patch", default="16.19")
    ap.add_argument("--tier", default="master_plus")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--champion")
    ap.add_argument("--lane")
    ap.add_argument("--refresh", action="store_true")
    ap.add_argument("--headful", action="store_true")
    args = ap.parse_args()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
