import asyncio
import os
import random
import pandas as pd
from bs4 import BeautifulSoup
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
OUTPUT_PATH = os.path.join(OUTPUT_DIR, "lol_counters_master_plus.csv")

async def scrape_champ(page, champ):
    url = f"https://u.gg/lol/champions/{champ}/matchups?rank=master_plus"
    print(f"Scraping {champ}...")
    
    matchups = []
    try:
        
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        
      
        await page.wait_for_selector(".rt-tbody", timeout=15000)
        
       
        html = await page.content()
        soup = BeautifulSoup(html, "html.parser")
        
        rows = soup.find_all("div", class_="rt-tr-group")
        
        for row in rows:
            cols = row.find_all("div", class_="rt-td")
            if len(cols) >= 5: 
                try:
                    enemy_champ = cols[0].text.strip()
                    win_rate = cols[1].text.strip()
                    matches = cols[2].text.strip()
                    win_rate_diff = cols[3].text.strip() if len(cols) > 3 else ""
                    
                    matchups.append({
                        "Champion": champ.capitalize(),
                        "Matchup": enemy_champ,
                        "Winrate": win_rate,
                        "WinRateDiff": win_rate_diff,
                        "Matches": matches
                    })
                except Exception:
                    pass
    except Exception as e:
        print(f" -> Failed to scrape {champ}. Reason: {e}")
        
    return matchups

async def main():
    all_data = []
    print(f"Initializing Playwright scraper. Saving to: {OUTPUT_PATH}")
    
    async with async_playwright() as p:
        
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36"
        )
        page = await context.new_page()
        
        
        await page.route("**/*", lambda route: route.continue_() if route.request.resource_type in ["document", "script", "xhr", "fetch"] else route.abort())

        for champ in champions:
            data = await scrape_champ(page, champ)
            all_data.extend(data)
            
            await asyncio.sleep(random.uniform(2, 4))
            
        await browser.close()
        
    if all_data:
        df = pd.DataFrame(all_data)
        df.to_csv(OUTPUT_PATH, index=False)
        print(f"SUCCESS: Matchup data saved to {OUTPUT_PATH}")
    else:
        print("Failed to collect any matchup data.")

if __name__ == "__main__":
    asyncio.run(main())