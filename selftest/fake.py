"""A fake adapter for tests/fixtures/Settings.qnt: the reference adapter, behind a proxy that misbehaves.

Usage: fake.py BEHAVIOR WHERE, with the names of selftest/Conform.qnt (e.g. `fake.py WrongShape InStep`).
Only requests of WHERE (`case` for InCase, `step` for InStep) are touched; the rest pass through.
"""

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

REFERENCE = Path(__file__).resolve().parent.parent / "tests" / "adapters" / "settings.py"
behavior, where = sys.argv[1], sys.argv[2]
target = {"InCase": "case", "InStep": "step"}[where]

reference = subprocess.Popen([sys.executable, str(REFERENCE)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             text=True, bufsize=1)
if reference.stdin is None or reference.stdout is None:  # PIPE always gives both; the stubs cannot say so
    sys.exit("cannot open pipes to the reference adapter")
to_reference, from_reference = reference.stdin, reference.stdout


def ask(msg: dict[str, Any]) -> dict[str, Any]:
    print(json.dumps(msg), file=to_reference, flush=True)
    return json.loads(from_reference.readline())


def other(tag: str) -> str:
    """A tag of the same type that differs from `tag`."""
    swaps = {"Saved": "Rejected", "Rejected": "Saved", "KeptWithError": "Saved",
             "Empty": "Edited", "Edited": "Empty"}
    return swaps[tag]


resets = 0
asked: set[str] = set()
for line in sys.stdin:
    msg = json.loads(line)
    if msg["type"] == "reset":
        resets += 1
    reply = ask(msg)
    if msg["type"] != target:
        print(json.dumps(reply), flush=True)
        continue
    obs = reply["observation"]
    if behavior == "WrongShape":
        obs = 1 if target == "case" else {**obs, "saved": int(obs["saved"])}
    elif behavior == "UnknownTag":
        obs = "Pending" if target == "case" else {**obs, "ui": "Loading"}
    elif behavior == "WrongValue":
        obs = other(obs) if target == "case" else {**obs, "draft": other(obs["draft"])}
    elif behavior == "Flaky":
        # case: the second time an input is asked, the answer changes. step: every other reset replays
        # differently, so the two replays of one trace never agree and no trace is compared.
        if target == "case":
            key = json.dumps(msg["input"], sort_keys=True)
            obs = other(obs) if key in asked else obs
            asked.add(key)
        elif resets % 2 == 0:
            obs = {**obs, "draft": other(obs["draft"])}
    elif behavior == "ErrorReply":
        print(json.dumps({"error": f"fake {behavior} in {target}"}), flush=True)
        continue
    elif behavior == "Silent":
        continue
    elif behavior == "Crash":
        sys.exit(3)
    print(json.dumps({"observation": obs}), flush=True)
