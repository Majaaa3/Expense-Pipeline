"""Compare results.csv with the hand-labelled tests/expected.csv."""
import csv
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def load(path):
    with path.open(encoding="utf-8", newline="") as file:
        return {row["id"]: row for row in csv.DictReader(file)}


expected, actual = load(ROOT / "tests/expected.csv"), load(ROOT / "results.csv")
differences = 0
for claim_id in sorted(expected.keys() | actual.keys(), key=int):
    for field in ("category", "amount_eur", "decision"):
        want = expected.get(claim_id, {}).get(field)
        got = actual.get(claim_id, {}).get(field)
        if want != got:
            differences += 1
            print(f"claim {claim_id}: {field} is {got}, expected {want}")
print(f"{differences} differences in {len(expected)} claims")
sys.exit(bool(differences))
