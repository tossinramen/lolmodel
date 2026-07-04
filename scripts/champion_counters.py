import os
import time
import pandas as pd
from bs4 import BeautifulSoup
from selenium import webdriver
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC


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

def setup_driver():
    chrome_options = Options()
    
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36")
    
    driver = webdriver.Chrome(options=chrome_options)
    return driver

def scrape_matchups():
    print(f"Initializing scraper. Data will be saved to: {OUTPUT_DIR}")
    driver = setup_driver()
    all_matchups_data = []
    
    
    for champ in champions:
        print(f"Scraping matchups for {champ}...")
        url = f"https://u.gg/lol/champions/{champ}/matchups?rank=master_plus"
        driver.get(url)
        
        try:
            
            WebDriverWait(driver, 10).until(
                EC.presence_of_element_located((By.CLASS_NAME, "rt-tbody"))
            )
            time.sleep(1.5)  
        except Exception as e:
            print(f"  -> Timeout or no table found for {champ}. Skipping.")
            continue
            
        soup = BeautifulSoup(driver.page_source, "html.parser")
        
        
        rows = soup.find_all("div", class_="rt-tr-group")
        
        for row in rows:
            cols = row.find_all("div", class_="rt-td")
            if len(cols) >= 5: 
                try:
                    
                    enemy_champ = cols[0].text.strip()
                    win_rate = cols[1].text.strip()
                    matches = cols[2].text.strip()
                    win_rate_diff = cols[3].text.strip() if len(cols) > 3 else ""
                    
                    all_matchups_data.append({
                        "Champion": champ.capitalize(),
                        "Matchup": enemy_champ,
                        "Winrate": win_rate,
                        "WinRateDiff": win_rate_diff,
                        "Matches": matches
                    })
                except Exception as e:
                    pass
        
        
        time.sleep(3) 

    driver.quit()
    
    
    if all_matchups_data:
        df = pd.DataFrame(all_matchups_data)
        output_path = os.path.join(OUTPUT_DIR, "lol_counters_master_plus.csv")
        df.to_csv(output_path, index=False)
        print(f"Successfully finished scraping! Data saved to {output_path}")
    else:
        print("No data was collected. Please check the page structure or your internet connection.")

if __name__ == "__main__":
    scrape_matchups()