"""Reference adapter for tests/fixtures/Settings.qnt. Bugs to inject are passed as arguments."""

import json
from typing import Any
import sys

BUGS = set(sys.argv[1:])
OBSERVED = ("ui", "draft", "saved")


def decide(i: dict[str, Any]) -> str:
    if i["role"] == "Viewer":
        return "Saved" if "viewer-saves" in BUGS else "Rejected"
    return "Saved" if i["net"] == "NetOk" else "KeptWithError"


state: dict[str, Any] = {}  # JSON off the wire, held as an adapter in any language would
fails = 0
viewer_calls = 0
for line in sys.stdin:
    msg = json.loads(line)
    kind = msg["type"]
    if kind == "reset":
        state = {}
        if "leaky" not in BUGS:
            fails = 0
        reply = {}
    elif kind == "case":
        answer = decide(msg["input"])
        if "flaky" in BUGS and msg["input"]["role"] == "Viewer":
            viewer_calls += 1
            if viewer_calls % 2 == 0:
                answer = "Saved"
        if "case-int" in BUGS:
            answer = 1
        if "case-pending" in BUGS and msg["input"]["role"] == "Viewer":
            answer = "Pending"
        reply = {"observation": answer}
    elif kind == "step":
        action, args = msg["action"], msg["args"]
        if action == "init":
            state = {"role": args["r"], "op": args["o"], "ui": "Editing", "draft": "Empty", "saved": False}
        elif action == "edit":
            state["draft"] = "Edited"
        elif action in ("save", "retry"):
            state["ui"] = "Saving"
        elif action == "respond":
            result = decide({"role": state["role"], "op": state["op"], "net": args["n"]})
            if result == "Saved":
                state.update(ui="Done", saved="retry-loses-save" not in BUGS or fails == 0)
            elif result == "KeptWithError":
                state["ui"] = "ErrorShown"
                fails += 1
                if BUGS & {"drop-draft", "leaky"} and fails >= 2:
                    state["draft"] = "Empty"
            else:
                state["ui"] = "Denied"
        obs = {k: state[k] for k in OBSERVED}
        if "int-bools" in BUGS:
            obs["saved"] = int(obs["saved"])
        if "missing-draft" in BUGS:
            del obs["draft"]
        if "loading" in BUGS and obs["ui"] == "Saving":
            obs["ui"] = "Loading"
        reply = {"observation": obs}
    else:
        reply = {"error": f"unknown message type {kind!r}"}
    print(json.dumps(reply), flush=True)
