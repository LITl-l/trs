"""Conformance: compare the adapter's observations with the model, which stays the only oracle."""

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from trs.adapter import Adapter, AdapterError
from trs.check import Finding
from trs.errors import QuintError
from trs.model import ModelRun, observed_vars, run_model
from trs.quint.ir import Module
from trs.quint.itf import Step, load_steps
from trs.quint.repl import evaluate
from trs.quint.values import QSet, canonical, parse, to_json


def has_stateless(mod: Module) -> bool:
    return "decide" in mod.defs and "ALL_INPUTS" in mod.defs


def stateless_findings(spec: Path, mod: Module, adapter: Adapter, quint: str = "quint") -> list[Finding]:
    # Every input, not a sample: ALL_INPUTS enumerates the whole (finite) input space.
    (text,) = evaluate(spec, mod.name, ["ALL_INPUTS.map(i => (i, decide(i)))"], quint)
    pairs = parse(text)
    if not isinstance(pairs, QSet):
        raise QuintError(f"ALL_INPUTS.map(i => (i, decide(i))) is not a set: {text[:200]}")
    found = []
    for inp, expected in sorted(((to_json(i), to_json(r)) for i, r in pairs.items), key=lambda p: canonical(p[0])):
        observed = adapter.case(inp)
        if canonical(expected) != canonical(observed):  # not ==: Python has 0 == False
            found.append(Finding("mismatch", f"case {canonical(inp)}",
                                 f"oracle {canonical(expected)} != observed {canonical(observed)}"))
    return found


def has_stateful(mod: Module) -> bool:
    return bool(observed_vars(mod))


def _args(step: Step) -> dict:
    return {k: to_json(v) for k, v in step.picks.items()}


def _observe(adapter: Adapter, steps: list[Step]) -> list[Any]:
    adapter.reset()
    return [adapter.step(s.action, _args(s)) for s in steps]


def _compare(spec: Path, mod: Module, adapter: Adapter, steps: list[Step], quint: str) -> tuple[int | None, ModelRun, list]:
    """First mismatching step index (None when all match or when the model rejects the steps)."""
    run = run_model(spec, mod, steps, quint)
    if run.invalid_at is not None:
        return None, run, []
    observed = _observe(adapter, steps)
    for k, (model, obs) in enumerate(zip(run.states, observed)):
        if canonical(to_json(model)) != canonical(obs):
            return k, run, observed
    return None, run, observed


@dataclass
class Counterexample:
    trace: str
    original_len: int
    steps: list[Step]
    model: list[Any]      # model projection after each step (Quint values)
    observed: list[Any]   # adapter observation after each step (JSON)

    def finding(self) -> Finding:
        k = len(self.steps) - 1
        step = self.steps[k]
        args = canonical(_args(step)) if step.picks else ""
        return Finding(
            "mismatch", f"{self.trace} step {k + 1} {step.action}{args}",
            f"model {canonical(to_json(self.model[k]))} != observed {canonical(self.observed[k])} "
            f"(shrunk from {self.original_len} steps)",
        )


def check_trace(spec: Path, mod: Module, adapter: Adapter, name: str, steps: list[Step],
                quint: str = "quint") -> Counterexample | None:
    k, run, _ = _compare(spec, mod, adapter, steps, quint)
    if k is None:
        if run.invalid_at is not None:
            raise QuintError(f"{name}: the model rejects step {run.invalid_at + 1} of this trace")
        return None
    original, steps = len(steps), steps[: k + 1]
    changed = True
    while changed:
        changed = False
        for i in range(len(steps) - 1, 0, -1):  # the initial step stays
            candidate = steps[:i] + steps[i + 1:]
            j, _, _ = _compare(spec, mod, adapter, candidate, quint)
            if j is not None:  # the model accepts it and it still mismatches
                steps, changed = candidate[: j + 1], True
                break
    k, run, observed = _compare(spec, mod, adapter, steps, quint)
    if k is None or k != len(steps) - 1:
        raise AdapterError(f"{name}: the mismatch did not reproduce on replay (is the adapter deterministic?)")
    return Counterexample(name, original, steps, run.states[: k + 1], observed[: k + 1])


def stateful_counterexamples(spec: Path, mod: Module, adapter: Adapter, traces: list[Path],
                             quint: str = "quint") -> list[Counterexample]:
    found: dict[str, Counterexample] = {}
    for path in traces:
        cx = check_trace(spec, mod, adapter, path.name.removesuffix(".itf.json"), load_steps(path), quint)
        if cx is not None:
            found.setdefault(canonical([[s.action, _args(s)] for s in cx.steps]), cx)
    return list(found.values())
