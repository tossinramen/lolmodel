import json
import os
import requests


SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ROOT_DIR = os.path.abspath(os.path.join(SCRIPT_DIR, ".."))
DATA_DIR = os.path.join(ROOT_DIR, "dota-data")

def fetch_pro_players():
    
    os.makedirs(DATA_DIR, exist_ok=True)
    out_file = os.path.join(DATA_DIR, "pro_players_mapping.json")

    print("Fetching pro player data from OpenDota...")
    url = "https://api.opendota.com/api/proPlayers"
    
    try:
        response = requests.get(url)
        response.raise_for_status()
        players = response.json()
        
        
        player_dict = {}
        for p in players:
            account_id = p.get("account_id")
            name = p.get("name")
            
            
            if account_id and name:
                player_dict[str(account_id)] = {
                    "name": name,
                    "team_name": p.get("team_name") or "Free Agent",
                    "team_tag": p.get("team_tag") or ""
                }
                
        print(f"Successfully processed {len(player_dict)} active/historical pro players.")
        
        with open(out_file, "w", encoding="utf-8") as f:
            json.dump(player_dict, f, indent=2, ensure_ascii=False)
            
        print(f"Saved mapping to: {out_file}")

    except requests.exceptions.RequestException as e:
        print(f"Failed to fetch data: {e}")

if __name__ == "__main__":
    fetch_pro_players()