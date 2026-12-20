"""Concrete examples in the spec: `run Example_*` and `run Twin_*` (ADR 0014).

An example is a fixed sequence of action calls joined by `then`, optionally checked with `expect`. `check` runs
it on the model; `conform` also sends it to the implementation, every time, next to the generated traces. A twin
is the same with a wrong answer in its `expect`: the spec must reject it, which shows the spec decides that answer.
"""

import json
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from trs.check import Finding
from trs.errors import QuintError
from trs.jsondata import Json, JsonObject, arr, obj, text
from trs.model import actions, run_model, target
from trs.quint.ir import Module
from trs.quint.itf import Step, load_steps
from trs.quint.repl import evaluate
from trs.quint.values import canonical, parse, to_json

PREFIXES = {"Example_": "example", "Twin_": "twin"}


@dataclass(frozen=True)
class Call:
    action: str
    args: tuple[str, ...]  # Quint expressions, in the order of the action's parameters


@dataclass(frozen=True)
class Example:
    name: str
    kind: str            # example | twin
    calls: tuple[Call, ...]
    expects: bool        # ends in .expect(...)
    last_fails: bool     # the last call is wrapped in .fail(): the spec says it is not enabled

    @property
    def replayed(self) -> tuple[Call, ...]:
        """The calls the model takes: a last call that must fail is not taken."""
        return self.calls[:-1] if self.last_fails else self.calls


class NotASequence(ValueError):
    pass


def _source(e: JsonObject) -> str:
    """A constant argument as Quint source (operators in normal form: `Rec("w", 1)`, `Set(1, 2)`)."""
    match e.get("kind"):
        case "name":
            return text(e, "name")
        case "int":
            return str(e["value"])
        case "bool":
            return "true" if e["value"] else "false"
        case "str":
            return json.dumps(e["value"], ensure_ascii=False)
        case "app":
            return f"{text(e, 'opcode')}({', '.join(_source(obj(a)) for a in arr(e, 'args'))})"
    raise NotASequence(f"an argument is not a constant expression ({e.get('kind')})")


def _picks_itself(mod: Module, action: str, seen: frozenset[str] = frozenset()) -> bool:
    """Whether the action, or an action or definition it uses, chooses values with nondet."""
    def walk(node: Json) -> bool:
        if isinstance(node, list):
            return any(walk(n) for n in node)
        if not isinstance(node, dict):
            return False
        if node.get("qualifier") == "nondet":
            return True
        name = node.get("opcode") if node.get("kind") == "app" else node.get("name")
        if isinstance(name, str) and name in mod.defs and name not in seen and name != action:
            if _picks_itself(mod, name, seen | {action}):
                return True
        return any(walk(v) for v in node.values())
    return walk(mod.defs[action].node.get("expr"))


def _call(mod: Module, name: str, args: tuple[str, ...]) -> Call:
    if _picks_itself(mod, name):
        raise NotASequence(f"{name} picks its values itself (nondet): call the action that takes them as parameters")
    return Call(name, args)


def _calls(e: JsonObject, mod: Module, last: bool) -> tuple[list[Call], bool, bool]:
    """The action calls of `e`, whether it ends in expect, and whether its last call is wrapped in fail."""
    known = actions(mod)
    if e.get("kind") == "name" and text(e, "name") in known:
        return [_call(mod, text(e, "name"), ())], False, False
    if e.get("kind") != "app":
        raise NotASequence(f"{e.get('kind')} is not an action call")
    op, args = text(e, "opcode"), [obj(a) for a in arr(e, "args")]
    if op == "then":
        first, _, _ = _calls(args[0], mod, False)
        rest, expects, fails = _calls(args[1], mod, last)
        return first + rest, expects, fails
    if op == "expect":
        calls, _, fails = _calls(args[0], mod, last)
        return calls, last, fails
    if op == "fail":
        if not last:
            raise NotASequence("only the last call can be wrapped in fail")
        calls, _, _ = _calls(args[0], mod, False)
        if len(calls) != 1:
            raise NotASequence("fail must wrap one action call")
        return calls, False, True
    if op in known:
        if len(args) != len(known[op]):
            raise NotASequence(f"{op} takes {len(known[op])} argument(s)")
        return [_call(mod, op, tuple(_source(a) for a in args))], False, False
    raise NotASequence(f"{op} is not an action call (use then, expect and fail around calls of the module's actions)")


def examples(mod: Module) -> tuple[list[Example], list[Finding]]:
    """The examples and twins, and a finding for each run that is not a fixed sequence of action calls."""
    found: list[Example] = []
    bad: list[Finding] = []
    for d in mod.decls:
        kind = next((k for p, k in PREFIXES.items() if d.name.startswith(p)), None)
        if d.kind != "def" or kind is None:
            continue
        if d.qualifier != "run":
            bad.append(Finding(kind, d.name, f"declare it with `run`, not `{d.qualifier}`"))
            continue
        try:
            calls, expects, fails = _calls(obj(d.node, "expr"), mod, True)
        except NotASequence as e:
            bad.append(Finding(kind, d.name, f"not a fixed sequence of action calls: {e}"))
            continue
        if kind == "twin" and (fails or not expects):
            bad.append(Finding(kind, d.name, "a twin ends in .expect(...) with the wrong answer, and has no fail"))
            continue
        found.append(Example(d.name, kind, tuple(calls), expects, fails))
    return found, bad


def steps(spec: Path, mod: Module, runs: list[Example], quint: str = "quint") -> dict[str, list[Step]]:
    """Each example's calls as steps the model replays: the action and its arguments by parameter name."""
    known = actions(mod)
    exprs = [a for ex in runs for c in ex.calls for a in c.args]
    values = iter([parse(v) for v in evaluate(spec, mod.name, exprs, quint)] if exprs else [])
    return {ex.name: [Step(c.action, {p: next(values) for p in known[c.action]}) for c in ex.calls] for ex in runs}


def _quint_test(spec: Path, mod: Module, names: list[str], quint: str) -> set[str]:
    """The names among `names` that `quint test` passes."""
    with tempfile.TemporaryDirectory(prefix="trs-") as tmp:
        out = Path(tmp) / "test.json"
        proc = subprocess.run([quint, "test", str(spec.resolve()), "--main", mod.name,
                               "--match", f"^({'|'.join(names)})$", "--out", str(out)],
                              capture_output=True, text=True, cwd=tmp, timeout=600)
        try:
            result: Json = json.loads(out.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise QuintError(f"quint test wrote no result (exit {proc.returncode}): "
                             f"{(proc.stderr or proc.stdout).strip()[-1000:]}") from None
    if arr(result, "errors"):
        raise QuintError(f"quint test failed: {json.dumps(arr(result, 'errors'))[:1000]}")
    return {text(n) for n in arr(result, "passed")}


def _show(step: Step, k: int) -> str:
    args = canonical({p: to_json(v) for p, v in step.picks.items()}) if step.picks else ""
    return f"step {k + 1} {step.action}{args}"


def example_findings(spec: Path, mod: Module, quint: str = "quint") -> list[Finding]:
    """Examples must hold on the model; twins must be rejected by their expect, after every step was taken."""
    runs, found = examples(mod)
    if not runs:
        return found
    all_steps = steps(spec, mod, runs, quint)
    passed = _quint_test(spec, mod, [ex.name for ex in runs], quint)
    for ex in runs:
        seq = all_steps[ex.name]
        run = run_model(spec, mod, seq, quint)
        disabled = run.invalid_at
        if ex.kind == "twin":
            if disabled is not None:
                found.append(Finding("twin", ex.name, f"{_show(seq[disabled], disabled)} is not enabled: the twin "
                                     "stops before its expect, so it does not show the spec rejects the answer"))
            elif ex.name in passed:
                found.append(Finding("twin", ex.name, "the spec accepts this wrong answer: its expect holds"))
            continue
        last = len(seq) - 1
        if ex.last_fails and disabled is None:
            found.append(Finding("example", ex.name, f"{_show(seq[last], last)} is enabled, but the example says "
                                 "it is not (fail)"))
        elif disabled is not None and not (ex.last_fails and disabled == last):
            found.append(Finding("example", ex.name, f"{_show(seq[disabled], disabled)} is not enabled"))
        elif ex.name not in passed:
            found.append(Finding("example", ex.name, f"its expect does not hold after {len(seq)} steps"))
    return found


def example_traces(spec: Path, mod: Module, traces: list[Path], quint: str = "quint") -> list[tuple[str, list[Step]]]:
    """The examples as steps to send to the adapter, under the action names Quint records in generated traces.

    A step the model replays with `initWith(r, o)` reaches the adapter as `init` when `init` picks r and o: the
    adapter knows the recorded names, so an example calling `initWith` is sent as `init`, as a trace would be.
    """
    runs, _ = examples(mod)
    runs = [ex for ex in runs if ex.kind == "example"]
    if not runs:
        return []
    recorded: dict[tuple[str, frozenset[str]], str] = {}
    for path in traces:
        for s in load_steps(path):
            recorded.setdefault((target(mod, s), frozenset(s.picks)), s.action)
    all_steps = steps(spec, mod, runs, quint)
    return [(ex.name, [Step(recorded.get((s.action, frozenset(s.picks)), s.action), s.picks)
                       for s in all_steps[ex.name][: len(ex.replayed)]]) for ex in runs]
