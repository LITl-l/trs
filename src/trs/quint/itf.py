"""ITF traces (Apalache ADR-015) as written by `quint run --mbt`: values, steps, records."""

import json
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from trs.errors import QuintError
from trs.quint.values import QMap, QSet, Variant

_UNIT = {"#tup": []}


def decode(v: Any) -> Any:
    if isinstance(v, (bool, str, int)):
        return v
    if isinstance(v, list):
        return [decode(x) for x in v]
    if isinstance(v, dict):
        if "#bigint" in v:
            return int(v["#bigint"])
        if "#tup" in v:
            return tuple(decode(x) for x in v["#tup"])
        if "#set" in v:
            return QSet([decode(x) for x in v["#set"]])
        if "#map" in v:
            return QMap([(decode(k), decode(x)) for k, x in v["#map"]])
        # A record whose only fields are `tag` and `value` would be read as a variant; specs avoid that shape.
        if set(v) == {"tag", "value"}:
            return Variant(v["tag"], None if v["value"] == _UNIT else decode(v["value"]))
        return {k: decode(x) for k, x in v.items()}
    raise ValueError(f"not an ITF value: {v!r}")


def encode(v: Any) -> Any:
    if isinstance(v, (bool, str)):
        return v
    if isinstance(v, int):
        return {"#bigint": str(v)}
    if isinstance(v, Variant):
        return {"tag": v.tag, "value": _UNIT if v.value is None else encode(v.value)}
    if isinstance(v, tuple):
        return {"#tup": [encode(x) for x in v]}
    if isinstance(v, QSet):
        return {"#set": [encode(x) for x in v.items]}
    if isinstance(v, QMap):
        return {"#map": [[encode(k), encode(x)] for k, x in v.items]}
    if isinstance(v, list):
        return [encode(x) for x in v]
    if isinstance(v, dict):
        return {k: encode(x) for k, x in v.items()}
    raise TypeError(f"no ITF form for {type(v).__name__}")


@dataclass
class Step:
    action: str
    picks: dict[str, Any] = field(default_factory=dict)


def steps_of(trace: dict) -> list[Step]:
    steps = []
    for n, state in enumerate(trace["states"]):
        try:
            action, picks = state["mbt::actionTaken"], state["mbt::nondetPicks"]
        except KeyError as e:
            raise ValueError(f"ITF state {n} has no {e.args[0]} (traces must come from `quint run --mbt`)") from None
        try:
            made = {k: decode(p["value"]) for k, p in picks.items() if p["tag"] == "Some"}
        except (TypeError, KeyError, AttributeError):
            raise ValueError(f"ITF state {n}: malformed mbt::nondetPicks") from None
        steps.append(Step(action, made))
    return steps


def load_steps(path: Path) -> list[Step]:
    return steps_of(json.loads(path.read_text(encoding="utf-8")))


def load_trace(path: Path) -> tuple[list[Step], list[dict[str, Any]]]:
    """The steps and, after each, the value of every state variable (the `::` bookkeeping left out)."""
    trace = json.loads(path.read_text(encoding="utf-8"))
    names = [v for v in trace["vars"] if "::" not in v]
    return steps_of(trace), [{v: decode(state[v]) for v in names} for state in trace["states"]]


def write_trace(path: Path, steps: list[Step], states: list[dict], observed: list[Any], source: str, note: str) -> Path:
    """Save steps as ITF that `load_steps` reads back. `states`: model projections; `observed`: adapter JSON."""
    names = list(states[0]) if states else []
    doc = {
        "#meta": {"format": "ITF", "source": source, "description": note},
        "vars": names + ["mbt::actionTaken", "mbt::nondetPicks", "trs::observed"],
        "states": [
            {
                "#meta": {"index": i},
                **{k: encode(v) for k, v in state.items()},
                "mbt::actionTaken": step.action,
                "mbt::nondetPicks": {k: {"tag": "Some", "value": encode(v)} for k, v in step.picks.items()},
                "trs::observed": obs,
            }
            for i, (step, state, obs) in enumerate(zip(steps, states, observed, strict=True))
        ],
    }
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def generate_traces(spec: Path, main: str, n: int, max_steps: int, seed: int, outdir: Path,
                    quint: str = "quint", timeout: float = 600) -> list[Path]:
    """Write `n` seeded `quint run --mbt` traces into `outdir` and return them in trace order."""
    outdir.mkdir(parents=True, exist_ok=True)  # --out-itf does not create its directory
    with tempfile.TemporaryFile("w+", encoding="utf-8") as log:  # piped output can be cut at 64 KiB (see repl.py)
        proc = subprocess.run(
            # --n-traces may not exceed --max-samples, so both are n.
            [quint, "run", str(spec), "--main", main, "--mbt", "--seed", str(seed),
             "--max-samples", str(n), "--n-traces", str(n), "--max-steps", str(max_steps),
             "--out-itf", str(outdir / "t{seq}.itf.json")],
            stdout=log, stderr=subprocess.STDOUT, text=True, timeout=timeout,
        )
        log.seek(0)
        tail = log.read()[-2000:]
    if proc.returncode != 0:
        raise QuintError(f"quint run failed (exit {proc.returncode}):\n{tail}")
    paths = sorted(outdir.glob("t*.itf.json"), key=lambda p: int(p.name[1:].split(".")[0]))
    if not paths:
        raise QuintError(f"quint run wrote no traces into {outdir}")
    return paths
