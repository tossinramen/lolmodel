import asyncio
import json
import os
import random
from urllib.parse import urlparse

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

# u.gg sits behind Cloudflare, which detects headless browsers well.
# Visible Chrome = most reliable. Once a full run works, try True and see
# if it still gets data; if rows come back empty, switch back to False.
HEADLESS = False

# How long to keep polling for the matchup table before giving up (seconds).
TABLE_TIMEOUT = 25

# Only traffic to these domains is allowed. Everything else (ads, trackers,
# analytics) is blocked - pages load faster and there's no junk in the logs.
ALLOWED_DOMAINS = (
    "u.gg",                    # the site itself + its api subdomains
    "bigbrain.gg",             # u.gg's static/stats CDN
    "cloudflare.com",          # bot-check challenge scripts
    "cloudflareinsights.com",
)

# Only JSON responses from u.gg's own domains count as "real" data.
DATA_DOMAINS = ("u.gg", "bigbrain.gg")

ROW_SELECTORS = ['div[role="row"]', "table tbody tr", "div.rt-tr-group"]

# Rank | Champion | Win Rate | Gold@15 | XP@15 | Kills@15 | CS@15 | JungleCS@15 | Matches
COLUMN_NAMES = [
    "Rank", "Matchup", "WinRate", "GoldDiff15", "XpDiff15",
    "KillsDiff15", "CsDiff15", "JungleCsDiff15", "Matches",
]


def domain_matches(host: str, domains: tuple) -> bool:
    host = (host or "").lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def load_already_scraped() -> set:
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
    """Pull cell text out of whichever row selector currently has content."""
    for selector in ROW_SELECTORS:
        try:
            count = await page.locator(selector).count()
        except Exception:
            continue
        if count >= 5:
            rows = await page.evaluate(
                """(selector) => {
                    const out = [];
                    document.querySelectorAll(selector).forEach(row => {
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
    """Keep only rows that look like matchup data (contain a % win rate)."""
    cleaned = []
    for cells in raw_rows:
        if not any("%" in c for c in cells):
            continue
        record = {"Champion": champ.capitalize()}
        for i, value in enumerate(cells):
            name = COLUMN_NAMES[i] if i < len(COLUMN_NAMES) else f"Col{i}"
            record[name] = value
        cleaned.append(record)
    return cleaned


async def wait_for_matchups(page, champ: str) -> list[dict]:
    """Poll until we actually see matchup rows (>=5 rows with a %), or time out.

    This is the fix for pages after the first one: previously we trusted the
    first selector hit, which could be ads/headers rendered before the table.
    """
    deadline = asyncio.get_event_loop().time() + TABLE_TIMEOUT
    scrolled = False
    while asyncio.get_event_loop().time() < deadline:
        raw = await extract_table_rows(page)
        matchups = clean_rows(champ, raw)
        if len(matchups) >= 5:
            return matchups
        # After a few seconds, nudge the page - some rows only mount on scroll.
        if not scrolled and raw:
            for _ in range(3):
                await page.mouse.wheel(0, 2000)
                await asyncio.sleep(0.3)
            scrolled = True
        await asyncio.sleep(1)
    # Return whatever partial data we found (may be empty).
    return clean_rows(champ, await extract_table_rows(page))


async def scrape_champ(page, champ: str, captured_json: dict) -> list[dict]:
    url = f"https://u.gg/lol/champions/{champ}/matchups?rank=master_plus"
    print(f"Scraping {champ}...")
    captured_json.clear()

    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        matchups = await wait_for_matchups(page, champ)

        if captured_json:
            with open(os.path.join(RAW_JSON_DIR, f"{champ}.json"), "w", encoding="utf-8") as f:
                json.dump(captured_json, f)

        if matchups:
            print(f" -> Got {len(matchups)} matchups for {champ}.")
        else:
            print(f" -> No table rows found for {champ} after {TABLE_TIMEOUT}s.")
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
        browser = await p.chromium.launch(headless=HEADLESS, channel="chrome")
        context = await browser.new_context(viewport={"width": 1600, "height": 950}, locale="en-US")
        page = await context.new_page()

        # Capture JSON only from u.gg's own domains (not ad networks).
        async def on_response(response):
            try:
                host = urlparse(response.url).hostname
                ctype = response.headers.get("content-type") or ""
                if domain_matches(host, DATA_DOMAINS) and "json" in ctype and "matchup" in response.url.lower():
                    captured_json[response.url] = await response.json()
                    print(f"    [captured data JSON] {response.url}")
            except Exception:
                pass

        page.on("response", on_response)

        # Block everything except u.gg + Cloudflare, plus heavy assets.
        async def router(route):
            req = route.request
            host = urlparse(req.url).hostname
            if not domain_matches(host, ALLOWED_DOMAINS):
                await route.abort()
            elif req.resource_type in ("image", "media", "font"):
                await route.abort()
            else:
                await route.continue_()

        await page.route("**/*", router)

        failed = []
        for champ in champions:
            if champ in already:
                continue
            data = await scrape_champ(page, champ, captured_json)
            if data:
                append_rows(data)  # checkpoint after every champion
            else:
                failed.append(champ)
            await asyncio.sleep(random.uniform(3, 6))

        await browser.close()

    if failed:
        print(f"\nDone, but these champions failed: {failed}")
        print("Re-run the script - it will skip everything already in the CSV")
        print("and retry only the failed ones.")
    else:
        print("\nSUCCESS: all champions scraped.")


if __name__ == "__main__":
    asyncio.run(main())