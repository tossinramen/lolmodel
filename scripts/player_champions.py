import asyncio
import os
import random
import pandas as pd
from bs4 import BeautifulSoup
from playwright.async_api import async_playwright

# The main player index URL for the season
PLAYER_LIST_URL = "https://gol.gg/players/list/season-S16/split-ALL/tournament-ALL/"

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__)) if "__file__" in locals() else os.getcwd()
DATA_DIR = os.path.join(os.path.dirname(SCRIPT_DIR), "data")
OUTPUT_PATH = os.path.join(DATA_DIR, "player_champions.csv")

os.makedirs(DATA_DIR, exist_ok=True)

async def get_all_players_and_ids(page, url):
    """Scrapes the main table to dynamically collect player names and their hidden IDs."""
    print(f"Fetching master player index from: {url}")
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        html = await page.content()
        soup = BeautifulSoup(html, 'html.parser')
        
        discovered_players = []
        seen_ids = set()
        
        # Target hyperlinks that route to individual player profiles
        links = soup.find_all('a', href=lambda x: x and 'player-stats/' in x)
        for link in links:
            name = link.get_text(strip=True)
            href = link['href']
            
            # Split URL parts to grab the numeric ID following 'player-stats'
            parts = href.split('/')
            if 'player-stats' in parts:
                idx = parts.index('player-stats')
                player_id = parts[idx + 1]
                
                if player_id.isdigit() and player_id not in seen_ids and name:
                    seen_ids.add(player_id)
                    discovered_players.append({"id": player_id, "name": name})
                    
        print(f"Successfully indexed {len(discovered_players)} unique players from the table.")
        return discovered_players
    except Exception as e:
        print(f"Error indexing player list: {e}")
        return []

async def scrape_player_champions(page, player_id, player_name):
    """Navigates to an individual profile to scrape their champion data matrix."""
    url = f"https://gol.gg/players/player-stats/{player_id}/season-ALL/split-ALL/tournament-ALL/"
    print(f"Scraping stats for {player_name} (ID: {player_id})...")
    
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=60000)
        html_content = await page.content()
        soup = BeautifulSoup(html_content, 'html.parser')
        
        tables = soup.find_all('table')
        champion_rows = []
        
        for table in tables:
            headers = [th.get_text(strip=True).lower() for th in table.find_all('th')]
            if 'champion' in headers or 'champions' in headers:
                rows = table.find_all('tr')[1:]  # Skip header row
                
                for row in rows:
                    tds = row.find_all('td')
                    if len(tds) >= 4:
                        champ_name = tds[0].get_text(strip=True)
                        games_played = tds[1].get_text(strip=True)
                        win_rate = tds[2].get_text(strip=True)
                        kda_val = tds[3].get_text(strip=True)
                        
                        if champ_name and any(char.isdigit() for char in games_played):
                            champion_rows.append({
                                "Player": player_name,
                                "Player ID": player_id,
                                "Champion": champ_name,
                                "Games": games_played,
                                "Win Rate": win_rate,
                                "KDA": kda_val
                            })
                break  # Break out once the accurate champion stats matrix table is captured
                
        return champion_rows
        
    except Exception as e:
        print(f" -> Error profiling player {player_name} (ID: {player_id}): {e}")
        return []

async def main():
    all_player_data = []
    
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context(
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        )
        page = await context.new_page()

        # Step 1: Dynamically pull every player and ID from the master index page
        players_list = await get_all_players_and_ids(page, PLAYER_LIST_URL)
        
        if not players_list:
            print("Process aborted: Could not retrieve player list index.")
            await browser.close()
            return

        # Step 2: Query profiles systematically using the discovered dataset
        for player in players_list:
            data = await scrape_player_champions(page, player["id"], player["name"])
            if data:
                all_player_data.extend(data)
                print(f" -> Collected {len(data)} champions.")
            else:
                print(f" -> No data parsed.")
            
            # Randomized safety delay window to respect server resources
            await asyncio.sleep(random.uniform(4.0, 6.5))
            
        await browser.close()
        
    if all_player_data:
        df = pd.DataFrame(all_player_data)
        df.to_csv(OUTPUT_PATH, index=False)
        print(f"\nSUCCESS: Data generation completed. {len(all_player_data)} total entries saved to {OUTPUT_PATH}")
    else:
        print("\nNo rows generated.")

if __name__ == "__main__":
    asyncio.run(main())