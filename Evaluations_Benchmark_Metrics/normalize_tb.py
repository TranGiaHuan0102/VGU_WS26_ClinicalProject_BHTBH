#!/usr/bin/env python3
import json
import os
import re
import sys
import tempfile
from pathlib import Path

if len(sys.argv) != 2:
    sys.exit("Usage: ./normalize_tb.py <file.jsonl>")

src = Path(sys.argv[1]).resolve()
if not src.is_file():
    sys.exit(f"File not found: {src}")

# "<Description> Tuberculosis": any text before the final word "Tuberculosis"
pattern = re.compile(r"^.+\s+Tuberculosis$")

total = changed = 0

# Write to a temp file in the same folder, then swap it in over the original
# only if everything succeeded, so a crash never leaves a half-written file.
fd, tmp_name = tempfile.mkstemp(dir=src.parent, suffix=".tmp")
try:
    with open(src, encoding="utf-8") as f_in, \
         os.fdopen(fd, "w", encoding="utf-8") as f_out:
        for line_no, line in enumerate(f_in, start=1):
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as e:
                raise SystemExit(f"Invalid JSON on line {line_no}: {e}")

            value = record.get("target_disease")
            if isinstance(value, str) and pattern.match(value.strip()):
                record["target_disease"] = "Tuberculosis"
                changed += 1

            f_out.write(json.dumps(record, ensure_ascii=False) + "\n")
            total += 1
    os.replace(tmp_name, src)
except BaseException:
    if os.path.exists(tmp_name):
        os.remove(tmp_name)
    raise

print(f"Processed {total} records, changed {changed}")
print(f"Updated in place: {src}")
