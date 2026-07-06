import pandas as pd
import json


df = pd.read_csv('data/champion_counters.csv')


counters_dict = {}

for index, row in df.iterrows():
    
    champ_a = str(row['Champion']).lower()
    champ_b = str(row['Matchup']).lower()
    matchup = f"{champ_a}|{champ_b}"
    
   
    winrate_str = str(row['WinRate']).replace('%', '')
    winrate = float(winrate_str) / 100.0
    
    
    gd15 = float(row['Gold Diff @15'])
    
   
    matches_str = str(row['Matches']).replace(',', '')
    matches = int(matches_str)
    
    
    counters_dict[matchup] = [winrate, gd15, matches]


with open('model/artifacts/counters_full.json', 'w') as f:
    json.dump(counters_dict, f)
    
print("Successfully generated counters_full.json!")