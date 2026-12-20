"""Replay steps on the model through the Quint REPL and project the observed state."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from trs.errors import QuintError
from trs.jsondata import Json
from trs.quint.ir import Module
from trs.quint.itf import Step
from trs.quint.repl import evaluate
from trs.quint.values import Value, parse, render
from trs.tags import parse_tags


def observed_vars(mod: Module) -> list[str]:
    return sorted(d.name for d in mod.decls
                  if d.kind == "var" and "observe" in parse_tags(d.doc))


def state_vars(mod: Module) -> list[str]:
    return sorted(d.name for d in mod.decls if d.kind == "var")


def witnesses(mod: Module) -> list[str]:
    return sorted(d.name for d in mod.decls if d.kind == "def" and d.name.startswith("Witness_"))


def actions(mod: Module) -> dict[str, list[str]]:
    return {name: d.params()
            for name, d in mod.defs.items()
            if d.qualifier == "action" and "::" not in name}  # q::init etc. are generated


def reached_actions(mod: Module, roots: Iterable[str]) -> set[str]:
    """`roots` and every action they call, directly or through other actions."""
    known = actions(mod)
    found: set[str] = set()
    todo = list(roots)
    while todo:
        name = todo.pop()
        if name in found or name not in mod.defs:
            continue
        found.add(name)

        def walk(node: Json) -> None:
            if isinstance(node, list):
                for n in node:
                    walk(n)
            elif isinstance(node, dict):
                ref = node.get("opcode") if node.get("kind") == "app" else node.get("name")
                if isinstance(ref, str) and ref in known:
                    todo.append(ref)
                for v in node.values():
                    walk(v)
        walk(mod.defs[name].node.get("expr"))
    return found


def target(mod: Module, step: Step) -> str:
    """The action that replays the step: its own if its parameters are exactly the picks; else the one whose are."""
    known, names = actions(mod), set(step.picks)
    if step.action in known and set(known[step.action]) == names:
        return step.action
    found = [a for a, params in known.items() if params and set(params) == names]
    if len(found) != 1:
        raise QuintError(
            f"cannot replay {step.action!r} with picks {sorted(names)}: "
            f"need exactly one action whose parameters are those names, found {found}"
        )
    return found[0]


def resolve(mod: Module, step: Step) -> str:
    """The expression that replays the step on the model (see `target`)."""
    name = target(mod, step)
    params = actions(mod)[name]
    return name if not params else f"{name}({', '.join(render(step.picks[p]) for p in params)})"


@dataclass
class ModelRun:
    states: list[dict[str, Value]]  # projection after each accepted step
    invalid_at: int | None          # index of the first step the model rejects
    probes: list[dict[str, Value]] = field(default_factory=list)  # each probe's value after each accepted step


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
        state = parse(out[at + 1])
        if not isinstance(state, dict):
            raise QuintError(f"projection {projection} is not a record: {out[at + 1][:200]}")
        run.states.append(state)
        run.probes.append({p: parse(out[at + 2 + j]) for j, p in enumerate(probes)})
    return run
