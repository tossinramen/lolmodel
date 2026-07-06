import asyncio
import os
import pandas as pd
from typing import Optional

from pydoll.browser.chromium import Chrome
from pydoll.browser.options import ChromiumOptions
from pydoll.extractor import ExtractionModel, Field

# Fully cleaned list of all champions formatted for U.GG URLs
champions = [
    "aatrox", "ahri", "akali", "akshan", "alistar", "ambessa", "amumu", "anivia", "annie", "aphelios",
    "ashe", "aurelionsol", "aurora", "azir", "bard", "belveth", "blitzcrank", "brand", "braum", "briar",
    "caitlyn", "camille", "cassiopeia", "chogath", "corki", "darius", "diana", "drmundo", "draven",
    "ekko", "elise", "evelynn", "ezreal", "fiddlesticks", "fiora", "fizz", "galio", "gangplank", "garen",
    "gnar", "gragas", "graves", "gwen", "hecarim", "heimerdinger", "hwei", "illaoi", "irelia", "ivern",
    "janna", "jarvaniv", "jax", "jayce", "jhin", "jinx", "kaisa", "kalista", "karma", "karthus", "kassadin",
    "katarina", "kayle", "kayn", "kennen", "khazix", "kindred", "kled", "kogmaw", "ksante", "leblanc",
    "leesin", "leona", "lillia", "lissandra", "locke", "lucian", "lulu", "lux", "malphite", "malzahar",
    "maokai", "masteryi", "mel", "milio", "missfortune", "mordekaiser", "morgana", "naafiri", "nami",
    "nasus", "nautilus", "neeko", "nidalee", "nilah", "nocturne", "nunu", "olaf", "orianna", "ornn",
    "pantheon", "poppy", "pyke", "qiyana", "quinn", "rakan", "rammus", "reksai", "rell", "renata",
    "renekton", "rengar", "riven", "rumble", "ryze", "samira", "sejuani", "senna", "seraphine", "sett",
    "shaco", "shen", "shyvana", "singed", "sion", "sivir", "skarner", "smolder", "sona", "soraka",
    "swain", "sylas", "syndra", "tahmkench", "taliyah", "talon", "taric", "teemo", "thresh", "tristana",
    "trundle", "tryndamere", "twistedfate", "twitch", "udyr", "urgot", "varus", "vayne", "veigar",
    "velkoz", "vex", "vi", "viego", "viktor", "vladimir", "volibear", "warwick", "wukong", "xayah",
    "xerath", "xinzhao", "yasuo", "yone", "yorick", "yunara", "yuumi", "zaahen", "zac", "zed", "zeri",
    "ziggs", "zilean", "zoe", "zyra"
]

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(OUTPUT_DIR, exist_ok=True)
OUTPUT_PATH = os.path.join(OUTPUT_DIR, "champion_counters.csv")

class UggMatchup(ExtractionModel):
    matchup_name: Optional[str] = Field(
        selector='.rt-td:nth-child(2)', 
        description='Opponent Champion Name',
        default=None
    )
    win_rate: Optional[str] = Field(
        selector='.rt-td:nth-child(3)', 
        description='Win Rate Percentage',
        default=None
    )
    gold_diff: Optional[str] = Field(
        selector='.rt-td:nth-child(4)', 
        description='Gold Difference at 15',
        default=None
    )
    xp_diff: Optional[str] = Field(
        selector='.rt-td:nth-child(5)', 
        description='XP Difference at 15',
        default=None
    )
    kills_diff: Optional[str] = Field(
        selector='.rt-td:nth-child(6)', 
        description='Kills Difference at 15',
        default=None
    )
    cs_diff: Optional[str] = Field(
        selector='.rt-td:nth-child(7)', 
        description='CS Difference at 15',
        default=None
    )
    matches: Optional[str] = Field(
        selector='.rt-td:nth-child(9)', 
        description='Total Matches Played',
        default=None
    )

async def scrape_champ(tab, champ: str):
    url = f"https://u.gg/lol/champions/{champ}/matchups?rank=master_plus"
    print(f"Scraping {champ} from U.GG (Master+)...")
    
    try:
        await tab.go_to(url)
        await asyncio.sleep(2)
        
        rows = await tab.extract_all(
            UggMatchup, 
            scope='.rt-tr-group', 
            timeout=10
        )
        
        matchups = []
        for row in rows:
            if row.matchup_name and row.win_rate:
                matchups.append({
                    "Champion": champ.capitalize(),
                    "Matchup": row.matchup_name.strip(),
                    "WinRate": row.win_rate.strip(),
                    "Gold Diff @15": row.gold_diff.strip() if row.gold_diff else "",
                    "XP Diff @15": row.xp_diff.strip() if row.xp_diff else "",
                    "Kills Diff @15": row.kills_diff.strip() if row.kills_diff else "",
                    "CS Diff @15": row.cs_diff.strip() if row.cs_diff else "",
                    "Matches": row.matches.strip() if row.matches else ""
                })
                
        return matchups

    except Exception as e:
        print(f" -> Failed {champ}: {e}")
        return []

async def main():
    options = ChromiumOptions()
    options.add_argument('--headless=new')
    options.add_argument('--disable-blink-features=AutomationControlled')
    options.add_argument('--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
    
    all_matchups = []
    
    async with Chrome(options=options) as browser:
        tab = await browser.start()
        
        for champ in champions:
            data = await scrape_champ(tab, champ)
            if data:
                all_matchups.extend(data)
            
            await asyncio.sleep(3)
            
    if all_matchups:
        df = pd.DataFrame(all_matchups)
        df.to_csv(OUTPUT_PATH, index=False)
        print(f"Done! Saved {len(all_matchups)} rows to {OUTPUT_PATH}")
    else:
        print("No data was scraped.")

if __name__ == "__main__":
    asyncio.run(main())