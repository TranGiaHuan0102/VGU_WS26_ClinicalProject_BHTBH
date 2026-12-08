#!/usr/bin/env python3
import csv
import sys
from pathlib import Path

if len(sys.argv) != 2:
    sys.exit("Usage: ./filter_hit_k.py <file.csv>")

src = Path(sys.argv[1]).resolve()
if not src.is_file():
    sys.exit(f"File not found: {src}")

dst_true = src.with_name(f"{src.stem}_hit_k_true.csv")
dst_false = src.with_name(f"{src.stem}_hit_k_failed.csv")

n_true = n_false = n_other = 0
with open(src, newline="", encoding="utf-8-sig") as f_in, \
     open(dst_true, "w", newline="", encoding="utf-8") as f_true, \
     open(dst_false, "w", newline="", encoding="utf-8") as f_false:
    reader = csv.DictReader(f_in)
    w_true = csv.DictWriter(f_true, fieldnames=reader.fieldnames)
    w_false = csv.DictWriter(f_false, fieldnames=reader.fieldnames)
    w_true.writeheader()
    w_false.writeheader()
    for row in reader:
        value = row["hit_at_k"].strip().lower()
        if value == "true":
            w_true.writerow(row)
            n_true += 1
        elif value == "false":
            w_false.writerow(row)
            n_false += 1
        else:
            n_other += 1

print(f"{n_true} rows -> {dst_true}")
print(f"{n_false} rows -> {dst_false}")
if n_other:
    print(f"Skipped {n_other} rows where hit_at_k was neither True nor False")