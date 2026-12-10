"""Replay steps on the model through the Quint REPL and project the observed state."""

from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from trs.errors import QuintError
from trs.quint.ir import Module
from trs.quint.itf import Step
from trs.quint.repl import evaluate
from trs.quint.values import parse, render
from trs.tags import parse_tags


def observed_vars(mod: Module) -> list[str]:
    return sorted(d["name"] for d in mod.decls
                  if d.get("kind") == "var" and "observe" in parse_tags(d.get("doc") or ""))


def state_vars(mod: Module) -> list[str]:
    return sorted(d["name"] for d in mod.decls if d.get("kind") == "var")


def witnesses(mod: Module) -> list[str]:
    return sorted(d["name"] for d in mod.decls if d.get("kind") == "def" and d["name"].startswith("Witness_"))


def _actions(mod: Module) -> dict[str, list[str]]:
    return {name: [p["name"] for p in d["expr"].get("params", [])]
            for name, d in mod.defs.items()
            if d.get("qualifier") == "action" and "::" not in name}  # q::init etc. are generated


def resolve(mod: Module, step: Step) -> str:
    """The step's action if its parameters are exactly the picks; else the one action whose parameters are."""
    actions, names = _actions(mod), set(step.picks)
    if step.action in actions and set(actions[step.action]) == names:
        target = step.action
    else:
        found = [a for a, params in actions.items() if params and set(params) == names]
        if len(found) != 1:
            raise QuintError(
                f"cannot replay {step.action!r} with picks {sorted(names)}: "
                f"need exactly one action whose parameters are those names, found {found}"
            )
        target = found[0]
    params = actions[target]
    return target if not params else f"{target}({', '.join(render(step.picks[p]) for p in params)})"


@dataclass
class ModelRun:
    states: list[Any]          # projection (dict of Quint values) after each accepted step
    invalid_at: int | None     # index of the first step the model rejects
    probes: list[dict[str, Any]] = field(default_factory=list)  # each probe's value after each accepted step


def run_model(spec: Path, mod: Module, steps: list[Step], quint: str = "quint",
              probes: Sequence[str] = ()) -> ModelRun:
    names = observed_vars(mod)
    projection = "{ " + ", ".join(f"{n}: {n}" for n in names) + " }"
    stride = 2 + len(probes)
    exprs: list[str] = []
    for step in steps:
        exprs += [resolve(mod, step), projection, *probes]
    out = evaluate(spec, mod.name, exprs, quint)
    run = ModelRun([], None)
    for k in range(len(steps)):
        at = stride * k
        if parse(out[at]) is not True:
            run.invalid_at = k
            return run
        run.states.append(parse(out[at + 1]))
        run.probes.append({p: parse(out[at + 2 + j]) for j, p in enumerate(probes)})
    return run
