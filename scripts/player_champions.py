import asyncio
import os
import pandas as pd
from typing import Optional

from pydoll.browser.chromium import Chrome
from pydoll.browser.options import ChromiumOptions
from pydoll.extractor import ExtractionModel, Field


players = [
    {"id": "5177", "name": "1xn"},
    {"id": "431", "name": "007x - TH"},
    {"id": "7053", "name": "0131"},
    {"id": "4768", "name": "0909 - CN"},
    {"id": "1505", "name": "0bsess - DE"},
    {"id": "5413", "name": "0din - CN"}
]

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUTPUT_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(OUTPUT_DIR, exist_ok=True)
OUTPUT_PATH = os.path.join(OUTPUT_DIR, "player_champions.csv")


class PlayerChampionStats(ExtractionModel):
    champion: Optional[str] = Field(
        selector='td:nth-child(1)', 
        description='Champion Name',
        default=None
    )
    games: Optional[str] = Field(
        selector='td:nth-child(2)', 
        description='Number of Games Played',
        default=None
    )
    win_rate: Optional[str] = Field(
        selector='td:nth-child(3)', 
        description='Win Rate',
        default=None
    )
    kda: Optional[str] = Field(
        selector='td:nth-child(4)', 
        description='KDA Ratio',
        default=None
    )

async def scrape_player(tab, player_id: str, player_name: str):
    url = f"https://gol.gg/players/player-stats/{player_id}/season-ALL/split-ALL/tournament-ALL/"
    print(f"Scraping champion data for {player_name} (ID: {player_id})...")
    
    try:
        await tab.go_to(url)
        
        await asyncio.sleep(2)
        
        
        rows = await tab.extract_all(
            PlayerChampionStats, 
            scope='tr', 
            timeout=10
        )
        
        player_data = []
        for row in rows:
            
            if row.champion and row.games and any(char.isdigit() for char in row.games):
                player_data.append({
                    "Player": player_name,
                    "Player ID": player_id,
                    "Champion": row.champion.strip(),
                    "Games": row.games.strip(),
                    "Win Rate": row.win_rate.strip() if row.win_rate else "",
                    "KDA": row.kda.strip() if row.kda else ""
                })
                
        return player_data

    except Exception as e:
        print(f" -> Failed {player_name}: {e}")
        return []

async def main():
    options = ChromiumOptions()
    options.add_argument('--headless=new')
    options.add_argument('--disable-blink-features=AutomationControlled')
    options.add_argument('--user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36')
    
    all_player_stats = []
    
    async with Chrome(options=options) as browser:
        tab = await browser.start()
        
        for player in players:
            data = await scrape_player(tab, player["id"], player["name"])
            if data:
                all_player_stats.extend(data)
            
            
            await asyncio.sleep(2)
            
    if all_player_stats:
        df = pd.DataFrame(all_player_stats)
        df.to_csv(OUTPUT_PATH, index=False)
        print(f"Done! Saved {len(all_player_stats)} rows to {OUTPUT_PATH}")
    else:
        print("No data was scraped.")

if __name__ == "__main__":
    asyncio.run(main())