import asyncio
import json
import os
import random
import re

import pandas as pd
from playwright.async_api import async_playwright

champions = [
    "aatrox", "ahri", "akali", "akshan", "alistar", "ambessa", "amumu", "anivia", "annie", "aphelios",
    "ashe", "aurelionsol", "aurora", "azir", "bard", "belveth", "blitzcrank", "brand", "braum", "briar",
    "caitlyn", "camille", "cassiopeia", "chogath", "corki", "darius", "diana", "drmundo", "draven",
    "ekko", "elise", "evelynn", "ezreal", "fiddlesticks", "fiora", "fizz", "galio", "gangplank", "garen",
    "gnar", "gragas", "graves", "gwen", "hecarim", "heimerdinger", "hwei", "illaoi", "irelia", "ivern",
    "janna", "jarvaniv", "jax", "jayce", "jhin", "jinx", "ksante", "kaisa", "kalista", "karma", "karthus",
    "kassadin", "katarina", "kayle", "kayn", "kennen", "khazix", "kindred", "kled", "kogmaw", "leblanc",
    "leesin", "leona", "lillia", "lissandra", "locke", "lucian", "lulu", "lux", "malphite", "malzahar",
    "maokai", "masteryi", "mel", "milio", "missfortune", "mordekaiser", "morgana", "naafiri", "nami",
    "nasus", "nautilus", "neeko", "nidalee", "nilah", "nocturne", "nunu", "olaf", "orianna", "ornn",
    "pantheon", "poppy", "pyke", "qiyana", "quinn", "rakan", "rammus", "reksai", "rell", "renata",
    "renekton", "rengar", "riven", "rumble", "ryze", "samira", "sejuani", "senna", "seraphine", "sett",
    "shaco", "shen", "shyvana", "singed", "sion", "sivir", "skarner", "smolder", "sona", "soraka", "swain",
    "sylas", "syndra", "tahmkench", "taliyah", "talon", "taric", "teemo", "thresh", "tristana", "trundle",
    "tryndamere", "twistedfate", "twitch", "udyr", "urgot", "varus", "vayne", "veigar", "velkoz", "vex",
    "vi", "viego", "viktor", "vladimir", "volibear", "warwick", "wukong", "xayah", "xerath", "xinzhao",
    "yasuo", "yone", "yorick", "yunara", "yuumi", "zaahen", "zac", "zed", "zeri", "ziggs", "zilean",
    "zoe", "zyra"
]

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_DIR = os.path.join(BASE_DIR, "data")
RAW_JSON_DIR = os.path.join(OUTPUT_DIR, "raw_json")
os.makedirs(OUTPUT_DIR, exist_ok=True)
os.makedirs(RAW_JSON_DIR, exist_ok=True)
OUTPUT_PATH = os.path.join(OUTPUT_DIR, "lol_counters_master_plus.csv")

# If Cloudflare keeps blocking you, set HEADLESS = False and watch it run.
# A real, visible Chrome window passes bot checks far more often.
HEADLESS = False

# Selectors to try for table rows, most specific first. u.gg has changed
# their markup before, so we try several generic patterns.
ROW_SELECTORS = [
    'div[role="row"]',
    "table tbody tr",
    "div.rt-tr-group",
]

# Column layout of the "More Stats" matchups table (from the site):
# Rank | Champion | Win Rate | +/-Gold@15 | +/-XP@15 | +/-Kills@15 | +/-CS@15 | +/-JungleCS@15 | Matches
COLUMN_NAMES = [
    "Rank", "Matchup", "WinRate", "GoldDiff15", "XpDiff15",
    "KillsDiff15", "CsDiff15", "JungleCsDiff15", "Matches",
]


def load_already_scraped() -> set:
    """Champs already in the CSV get skipped, so the script is resumable."""
    if not os.path.exists(OUTPUT_PATH):
        return set()
    try:
        df = pd.read_csv(OUTPUT_PATH)
        return set(df["Champion"].str.lower().unique())
    except Exception:
        return set()


def append_rows(rows: list):
    df = pd.DataFrame(rows)
    header = not os.path.exists(OUTPUT_PATH)
    df.to_csv(OUTPUT_PATH, mode="a", header=header, index=False)


async def extract_table_rows(page) -> list[list[str]]:
    """Pull cell text out of the rendered table, without relying on class names."""
    for selector in ROW_SELECTORS:
        count = await page.locator(selector).count()
        if count >= 5:  # a real matchup table has many rows
            rows = await page.evaluate(
                """(selector) => {
                    const out = [];
                    document.querySelectorAll(selector).forEach(row => {
                        // Grab cell-like children; fall back to direct children.
                        let cells = row.querySelectorAll('[role="gridcell"], [role="cell"], td, .rt-td');
                        if (cells.length === 0) cells = row.children;
                        const texts = Array.from(cells).map(c => c.innerText.trim().replace(/\\n+/g, ' '));
                        if (texts.length >= 3) out.push(texts);
                    });
                    return out;
                }""",
                selector,
            )
            if rows:
                return rows
    return []


def clean_rows(champ: str, raw_rows: list[list[str]]) -> list[dict]:
    """Keep only rows that look like matchup data (have a % win rate)."""
    cleaned = []
    for cells in raw_rows:
        if not any("%" in c for c in cells):
            continue  # header row or junk
        record = {"Champion": champ.capitalize()}
        for i, value in enumerate(cells):
            name = COLUMN_NAMES[i] if i < len(COLUMN_NAMES) else f"Col{i}"
            record[name] = value
        cleaned.append(record)
    return cleaned


async def scrape_champ(page, champ: str, captured_json: dict) -> list[dict]:
    url = f"https://u.gg/lol/champions/{champ}/matchups?rank=master_plus"
    print(f"Scraping {champ}...")

    captured_json.clear()

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)

        # Wait for real rows to appear instead of sleeping blindly.
        found = False
        for selector in ROW_SELECTORS:
            try:
                await page.wait_for_selector(selector, timeout=8000)
                found = True
                break
            except Exception:
                continue
        if not found:
            # Give slow loads one more chance.
            await asyncio.sleep(5)

        # Scroll to the bottom so lazily-rendered rows mount.
        for _ in range(4):
            await page.mouse.wheel(0, 2500)
            await asyncio.sleep(0.5)

        raw_rows = await extract_table_rows(page)
        matchups = clean_rows(champ, raw_rows)

        # Save any matchup-related JSON the page fetched, as a backup dataset.
        if captured_json:
            path = os.path.join(RAW_JSON_DIR, f"{champ}.json")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(captured_json, f)

        if not matchups:
            print(f" -> No table rows parsed for {champ}. "
                  f"Captured {len(captured_json)} raw JSON responses instead.")
        else:
            print(f" -> Got {len(matchups)} matchups for {champ}.")
        return matchups

    except Exception as e:
        print(f" -> Failed to scrape {champ}. Reason: {e}")
        return []


async def main():
    already = load_already_scraped()
    if already:
        print(f"Resuming. {len(already)} champions already in CSV, skipping them.")
    print(f"Saving to: {OUTPUT_PATH}")

    captured_json: dict = {}

    async with async_playwright() as p:
        # channel="chrome" uses your installed Chrome, which looks less like a bot
        # than bundled Chromium. Remove the argument if you don't have Chrome installed.
        browser = await p.chromium.launch(headless=HEADLESS, channel="chrome")

        context = await browser.new_context(
            viewport={"width": 1600, "height": 950},
            locale="en-US",
        )
        page = await context.new_page()

        # Capture matchup JSON the page fetches in the background.
        async def on_response(response):
            try:
                url = response.url
                if "matchup" in url.lower() and "json" in (response.headers.get("content-type") or ""):
                    captured_json[url] = await response.json()
                    print(f"    [captured JSON] {url}")
            except Exception:
                pass

        page.on("response", on_response)

        # Block only heavy assets. Keep CSS: stripping it can break rendering
        # and makes the browser look more suspicious.
        await page.route(
            "**/*",
            lambda route: route.abort()
            if route.request.resource_type in ("image", "media", "font")
            else route.continue_(),
        )

        failed = []
        for champ in champions:
            if champ in already:
                continue

            data = await scrape_champ(page, champ, captured_json)
            if data:
                append_rows(data)  # checkpoint immediately
            else:
                failed.append(champ)

            await asyncio.sleep(random.uniform(3, 6))

        await browser.close()

    if failed:
        print(f"\nDone, but these champions failed: {failed}")
        print("Tip: check data/raw_json/ for captured API responses, and look at the")
        print("printed '[captured JSON]' URLs - hitting that endpoint directly with")
        print("the 'requests' library is much faster and more reliable than a browser.")
    else:
        print("\nSUCCESS: all champions scraped.")


if __name__ == "__main__":
    asyncio.run(main())