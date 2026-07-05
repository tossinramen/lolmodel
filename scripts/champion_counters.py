import asyncio
import os
import pandas as pd
from typing import Optional

from pydoll.browser.chromium import Chrome
from pydoll.browser.options import ChromiumOptions
from pydoll.extractor import ExtractionModel, Field


champions = [
    "aatrox", "ahri", "akali" 
]


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(OUTPUT_DIR, exist_ok=True)
OUTPUT_PATH = os.path.join(OUTPUT_DIR, "ugg_counters.csv")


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
    matches: Optional[str] = Field(
        selector='.rt-td:nth-child(9)', 
        description='Total Matches Played',
        default=None
    )

async def scrape_champ(tab, champ: str):
    url = f"https://u.gg/lol/champions/{champ}/matchups?rank=master"
    print(f"Scraping {champ} from U.GG...")
    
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