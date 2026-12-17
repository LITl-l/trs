"""Adapter for selftest/Conform.qnt: runs trs conform with a fake adapter and reports what it said.

Each `case` input names a behavior and where it happens; this runs `trs conform tests/fixtures/Settings.qnt` with
`selftest/fake.py BEHAVIOR WHERE` and answers the exit code and the kinds of findings printed.
"""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = ROOT / "tests" / "fixtures" / "Settings.qnt"
FAKE = Path(__file__).resolve().parent / "fake.py"
EXITS = {0: "Clean", 1: "Findings", 2: "Failed"}
KINDS = {"mismatch": "Mismatch", "nondeterministic": "Nondeterministic", "unexercised": "Unexercised"}
# Five traces with seed 1 reach Witness_RetrySaved, so no unexercised finding hides what is being tested. The
# reference adapter answers in milliseconds: a short timeout keeps Silent quick.
CONFORM = ["--no-sandbox", "--traces", "5", "--seed", "1", "--search-samples", "0", "--adapter-timeout", "3"]


def conform(behavior: str, where: str) -> dict[str, object]:
    env = {**os.environ, "PYTHONPATH": os.pathsep.join([str(ROOT / "src"), os.environ.get("PYTHONPATH", "")])}
    fake = f"{sys.executable} {FAKE} {behavior} {where}"
    proc = subprocess.run([sys.executable, "-m", "trs", "conform", str(SETTINGS), "--adapter", fake, *CONFORM],
                          capture_output=True, text=True, env=env, timeout=600)
    if proc.returncode not in EXITS:
        raise RuntimeError(f"trs exited {proc.returncode}: {proc.stderr[-2000:]}")
    found = {m for m in re.findall(r"^\[([a-z]+)\]", proc.stdout, re.MULTILINE)}
    # A kind the spec lacks goes out as its own tag: the comparison reports it as a mismatch.
    return {"exit": EXITS[proc.returncode], "findings": sorted(KINDS.get(k, k) for k in found)}


for line in sys.stdin:
    msg = json.loads(line)
    try:
        if msg["type"] == "case":
            reply: dict[str, object] = {"observation": conform(msg["input"]["behavior"], msg["input"]["where"])}
        else:
            reply = {}  # reset; the spec has no observed state, so no step is sent
    except Exception as e:  # noqa: BLE001 - every failure is the adapter's error to report
        reply = {"error": f"{type(e).__name__}: {e}"}
    print(json.dumps(reply), flush=True)
