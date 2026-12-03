"""Test adapter: answers every case with what reading its input's `path` gave (size, or the error name)."""

import json
import sys
from pathlib import Path

for line in sys.stdin:
    msg = json.loads(line)
    if msg["type"] == "case":
        try:
            seen = len(Path(msg["input"]["path"]).read_bytes())
        except OSError as e:
            seen = type(e).__name__
        reply = {"observation": seen}
    else:
        reply = {}
    print(json.dumps(reply), flush=True)
