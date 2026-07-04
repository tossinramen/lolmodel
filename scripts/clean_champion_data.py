import pandas as pd
import os
import re


years = [2023, 2024, 2025, 2026]


BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INPUT_DIR = os.path.join(BASE_DIR, "unprocessed_data")
OUTPUT_DIR = os.path.join(BASE_DIR, "data")


os.makedirs(OUTPUT_DIR, exist_ok=True)

def clean_champion_name(name):
    """
    Fixes duplicated names like "Orianna Orianna" -> "Orianna"
    or "Jarvan IV Jarvan IV" -> "Jarvan IV"
    """
    if not isinstance(name, str):
        return name
        
    name = name.strip()
    words = name.split()
    
    
    if len(words) % 2 == 0:
        half_idx = len(words) // 2
        first_half = words[:half_idx]
        second_half = words[half_idx:]
        
        if first_half == second_half:
            return " ".join(first_half)
            
    return name

def main():
    for year in years:
        input_file = os.path.join(INPUT_DIR, f"lol_champions_{year}.csv")
        output_file = os.path.join(OUTPUT_DIR, f"lol_champions_{year}_cleaned.csv")
        
        if os.path.exists(input_file):
            print(f"Processing {input_file}...")
            
            try:
                
                df = pd.read_csv(input_file, sep=None, engine='python') 
                     
                
                target_col = None
                for col in df.columns:
                    if col.strip().lower() == 'champion':
                        target_col = col
                        break
                        
                if target_col:
                    df[target_col] = df[target_col].apply(clean_champion_name)
                else:
                    print(f"  -> Could not find a 'Champion' column in {year}. Skipping name clean.")

                V
                df.to_csv(output_file, index=False)
                print(f"  -> Successfully saved cleaned data to {output_file}")
                
            except Exception as e:
                print(f"Error processing {input_file}: {e}")
        else:
            print(f"Warning: File not found - {input_file}")

if __name__ == "__main__":
    main()