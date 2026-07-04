import asyncio
import os
import random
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
os.makedirs(OUTPUT_DIR, exist_ok=True)
OUTPUT_PATH = os.path.join(OUTPUT_DIR, "mobalytics_counters_master_plus.csv")

async def scrape_champ(page, champ: str) -> list[dict]:
    url = f"https://mobalytics.gg/lol/champions/{champ}/counters?rank=MasterPlus"
    print(f"Scraping {champ}...")
    
    matchups = []
    try:
        # We only need the DOM to load enough for the window object to be populated
        await page.goto(url, wait_until="domcontentloaded", timeout=45000)
        
        # Directly extract the preloaded JSON state!
        state = await page.evaluate("window.__PRELOADED_STATE__")
        
        if not state or 'apollo' not in state or 'dynamic' not in state['apollo']:
            print(f" -> Could not find preloaded state for {champ}.")
            return matchups

        dynamic_data = state['apollo']['dynamic']
        
        # Locate the key that contains the counter data
        counter_key = next((k for k in dynamic_data.keys() if "countersOptions" in k and "sort" in k), None)
        
        if not counter_key or 'options' not in dynamic_data[counter_key]:
            print(f" -> No counter data found in state for {champ}.")
            return matchups
            
        options = dynamic_data[counter_key]['options']
        
        for option in options:
            enemy_slug = option.get('matchupSlug', '').capitalize()
            role = option.get('matchupRole', 'UNKNOWN')
            
            # The 'counterMetrics' object contains all the raw data for the matchup
            metrics = option.get('counterMetrics', {})
            
            wins = metrics.get('wins', 0)
            losses = metrics.get('looses', 0) # Note: Mobalytics spells "losses" as "looses" in their API
            matches = wins + losses
            
            if matches > 0:
                winrate = round((wins / matches) * 100, 2)
                
                matchups.append({
                    "Champion": champ.capitalize(),
                    "Matchup": enemy_slug,
                    "Role": role,
                    "Winrate": f"{winrate}%",
                    "Matches": matches,
                    "GoldDiff15": round(metrics.get('gd15', 0), 1),
                    "XpDiff15": round(metrics.get('xpd15', 0), 1),
                    "CsDiff15": round(metrics.get('csd15', 0), 1),
                    "JungleCsDiff15": round(metrics.get('jungle_csd15', 0), 1)
                })
                
        print(f" -> Successfully extracted {len(matchups)} matchups for {champ}.")
        
    except Exception as e:
        print(f" -> Failed to scrape {champ}. Reason: {e}")
        
    return matchups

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

async def main():
    already = load_already_scraped()
    if already:
        print(f"Resuming. {len(already)} champions already in CSV, skipping them.")
    print(f"Saving to: {OUTPUT_PATH}")
    
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = await context.new_page()
        
        # Block images, fonts, and css to speed up loading significantly
        await page.route("**/*", lambda route: route.continue_() if route.request.resource_type in ["document", "script", "xhr", "fetch"] else route.abort())

        failed = []
        for champ in champions:
            if champ in already:
                continue
                
            data = await scrape_champ(page, champ)
            
            if data:
                append_rows(data) # Checkpoint data immediately
            else:
                failed.append(champ)
            
            # Brief sleep to be polite to their servers
            await asyncio.sleep(random.uniform(2, 4))
            
        await browser.close()
        
    if failed:
        print(f"\nDone, but these champions failed: {failed}")
        print("Re-run the script - it will skip everything already in the CSV and retry the failed ones.")
    else:
        print("\nSUCCESS: All champions scraped from Mobalytics.")

if __name__ == "__main__":
    asyncio.run(main())