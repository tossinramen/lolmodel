import os
import pandas as pd
from botasaurus.browser import browser, Driver
from botasaurus.soup import Soup

# Truncated list for testing, replace with your full list
champions = [
    "aatrox", "ahri", "akali" 
]

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(OUTPUT_DIR, exist_ok=True)
OUTPUT_PATH = os.path.join(OUTPUT_DIR, "ugg_counters.csv")

# The @browser decorator handles the anti-detect Chromium instance automatically
@browser(
    headless=True,
    block_images=True, # Speeds up loading by skipping images
    output=None # We will handle saving with Pandas
)
def scrape_champ(driver: Driver, data: dict):
    champ = data["champion"]
    url = f"https://u.gg/lol/champions/{champ}/matchups?rank=master"
    print(f"Scraping {champ} from U.GG...")
    
    try:
        driver.get(url)
        
        # U.GG's data tables use the .rt-tr-group class for rows
        # Wait for the table to render in the DOM
        driver.wait_for_element(".rt-tr-group", wait=15)
        
        # Grab the page source into a BeautifulSoup object for easy parsing
        soup = driver.soup
        
        matchups = []
        rows = soup.select(".rt-tr-group")
        
        for row in rows:
            cols = row.select(".rt-td")
            
            # Based on the screenshot, there are multiple columns. 
            # Col 1: Champion Name, Col 2: Win Rate, Col 8: Matches
            if len(cols) >= 9:
                # Extract text and strip whitespace
                matchup_champ = cols[1].text.strip()
                win_rate = cols[2].text.strip()
                matches = cols[8].text.strip()
                
                if matchup_champ:
                    matchups.append({
                        "Champion": champ.capitalize(),
                        "Matchup": matchup_champ,
                        "WinRate": win_rate,
                        "Matches": matches
                    })
                    
        return matchups

    except Exception as e:
        print(f" -> Failed {champ}: {e}")
        return []

def main():
    all_matchups = []
    
    # Prepare data dictionaries for Botasaurus
    tasks = [{"champion": champ} for champ in champions]
    
    # Run the scraper. Botasaurus will process the list automatically.
    results = scrape_champ(tasks)
    
    # Flatten the list of lists returned by the scraper
    for result in results:
        if result:
            all_matchups.extend(result)
            
    # Save the data model to CSV
    if all_matchups:
        df = pd.DataFrame(all_matchups)
        df.to_csv(OUTPUT_PATH, index=False)
        print(f"Done! Saved {len(all_matchups)} rows to {OUTPUT_PATH}")
    else:
        print("No data was scraped.")

if __name__ == "__main__":
    main()