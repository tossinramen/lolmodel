import pandas as pd
import json


df = pd.read_csv('data/player_champions.csv')


player_stats_dict = {}

for index, row in df.iterrows():
    
    player = str(row['Player']).lower()
    champ = str(row['Champion']).lower()
    key = f"{player}|{champ}"
    
    
    winrate_str = str(row['Win Rate']).replace('%', '')
    winrate = float(winrate_str) / 100.0
    
    
    games = int(row['Games'])
    
    
    player_stats_dict[key] = [winrate, games]

with open('model/artifacts/player_stats.json', 'w') as f:
    json.dump(player_stats_dict, f)
    
print("Successfully generated player_stats.json!")