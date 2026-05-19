"""Download the three BigCode datasets to ./code_benchmark/."""

from pathlib import Path
from datasets import load_dataset

DATA_DIR = Path(__file__).parents[1] / "code_benchmark"
DATA_DIR.mkdir(exist_ok=True)

datasets = [
    ("bigcode/bigcodereward",                    DATA_DIR / "bigcodereward"),
    ("bigcode/bigcodearena-preference-5k",        DATA_DIR / "bigcodearena-preference-5k"),
    ("bigcode/bigcodereward-experiment-results",  DATA_DIR / "bigcodereward-experiment-results"),
]

for repo_id, dest in datasets:
    if dest.exists():
        print(f"SKIP  {dest.name} (already exists)")
        continue
    print(f"Downloading {repo_id} → {dest} ...")
    ds = load_dataset(repo_id)
    ds.save_to_disk(dest)
    print(f"  Done: {dest}")

print("\nAll datasets ready.")
