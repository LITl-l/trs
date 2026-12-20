"""Conformance: compare the adapter's observations with the model, which stays the only oracle."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from trs.adapter import Adapter, AdapterError
from trs.check import Finding
from trs.errors import QuintError
from trs.jsondata import Json, JsonObject
from trs.model import ModelRun, observed_vars, run_model, target, witnesses
from trs.protocol import Type, decide_type, normalize, observation_type, shape_error, unknown_tags
from trs.quint.ir import Module
from trs.quint.itf import Step, load_steps, search_trace
from trs.quint.repl import evaluate
from trs.quint.values import QSet, Value, canonical, parse, render, to_json


def has_stateless(mod: Module) -> bool:
    return "decide" in mod.defs and "ALL_INPUTS" in mod.defs


def _case(pair: Value) -> tuple[Value, Value]:
    if not (isinstance(pair, tuple) and len(pair) == 2):
        raise QuintError(f"ALL_INPUTS.map(i => (i, decide(i))) holds a non-pair: {render(pair)[:200]}")
    return pair[0], pair[1]


def stateless_findings(spec: Path, mod: Module, adapter: Adapter, quint: str = "quint") -> list[Finding]:
    return stateless_check(spec, mod, adapter, quint)[0]


def stateless_check(spec: Path, mod: Module, adapter: Adapter, quint: str = "quint") -> tuple[list[Finding], int]:
    """The findings, and how many inputs were compared.

    Every input, not a sample: ALL_INPUTS enumerates the whole (finite) input space."""
    (text,) = evaluate(spec, mod.name, ["ALL_INPUTS.map(i => (i, decide(i)))"], quint)
    pairs = parse(text)
    if not isinstance(pairs, QSet):
        raise QuintError(f"ALL_INPUTS.map(i => (i, decide(i))) is not a set: {text[:200]}")
    cases = sorted(((to_json(i), to_json(r)) for i, r in map(_case, pairs.items)), key=lambda c: canonical(c[0]))
    shape = decide_type(mod)

    def ask(inp: Json) -> Json:
        return _checked(shape, adapter.case(inp), f"case {canonical(inp)}")

    first = [ask(inp) for inp, _ in cases]
    # The second pass runs in the other order: an answer must not depend on what was asked before.
    second = [ask(inp) for inp, _ in reversed(cases)][::-1]
    found: list[Finding] = []
    for (inp, expected), a, b in zip(cases, first, second):
        where = f"case {canonical(inp)}"
        if canonical(a) != canonical(b):
            found.append(Finding("nondeterministic", where, f"first {canonical(a)} != second {canonical(b)}"))
        elif canonical(expected) != canonical(a):  # not ==: Python has 0 == False
            found.append(Finding("mismatch", where, f"oracle {canonical(expected)} != observed {canonical(a)}"
                                 + _unknown_note(unknown_tags(shape, a))))
    return found, len(cases)


def _checked(shape: Type, observation: Json, where: str) -> Json:
    """The observation with sets and maps ordered, once its JSON shape is the spec's (ADR 0011)."""
    error = shape_error(shape, observation)
    if error is not None:
        raise AdapterError(f"{where}: {error}")
    return normalize(shape, observation)


def _unknown_note(unknown: list[str]) -> str:
    if not unknown:
        return ""
    return (f" ({'; '.join(unknown)}: the implementation reached a state the model lacks, "
            "or the adapter maps a state to the wrong tag)")


def has_stateful(mod: Module) -> bool:
    return bool(observed_vars(mod))


def _args(step: Step) -> JsonObject:
    return {k: to_json(v) for k, v in step.picks.items()}


def _observe(mod: Module, adapter: Adapter, name: str, steps: list[Step]) -> list[Json]:
    shape = observation_type(mod)
    adapter.reset()
    return [_checked(shape, adapter.step(s.action, _args(s)), f"{name} step {k + 1} {s.action}")
            for k, s in enumerate(steps)]


def _compare(spec: Path, mod: Module, adapter: Adapter, name: str, steps: list[Step], quint: str,
             probes: Sequence[str] = ()) -> tuple[int | None, ModelRun, list[Json]]:
    """First mismatching step index (None when all match or when the model rejects the steps)."""
    run = run_model(spec, mod, steps, quint, probes)
    if run.invalid_at is not None:
        return None, run, []
    observed = _observe(mod, adapter, name, steps)
    for k, (model, obs) in enumerate(zip(run.states, observed)):
        if canonical(to_json(model)) != canonical(obs):
            return k, run, observed
    return None, run, observed


class Unreproducible(AdapterError):
    """A shrunk mismatch stopped reproducing: the adapter is nondeterministic."""


@dataclass
class Counterexample:
    trace: str
    original_len: int
    steps: list[Step]
    model: list[dict[str, Value]]  # model projection after each step
    observed: list[Json]           # adapter observation after each step
    unknown: list[str] = field(default_factory=list)  # tags in the last observation the model lacks

    def finding(self) -> Finding:
        k = len(self.steps) - 1
        step = self.steps[k]
        args = canonical(_args(step)) if step.picks else ""
        return Finding(
            "mismatch", f"{self.trace} step {k + 1} {step.action}{args}",
            f"model {canonical(to_json(self.model[k]))} != observed {canonical(self.observed[k])} "
            f"(shrunk from {self.original_len} steps)" + _unknown_note(self.unknown),
        )


def shrink[S](steps: list[S], first_mismatch: Callable[[list[S]], int | None]) -> list[S]:
    """`steps`, which mismatches first at its last step, with steps removed while it still mismatches.

    `first_mismatch` gives the index of the first mismatching step, or None when all match or the model rejects
    the steps. The result keeps the initial step, ends at its first mismatch, and removing any other single step
    makes it match or be rejected.
    """
    changed = True
    while changed:
        changed = False
        # The initial step stays. So does the last: it is the first mismatch, so without it every step matches.
        for i in range(len(steps) - 2, 0, -1):
            candidate = steps[:i] + steps[i + 1:]
            j = first_mismatch(candidate)
            if j is not None:  # the model accepts it and it still mismatches
                steps, changed = candidate[: j + 1], True
                break
    return steps


def check_trace(spec: Path, mod: Module, adapter: Adapter, name: str, steps: list[Step],
                quint: str = "quint") -> Counterexample | None:
    return _check(spec, mod, adapter, name, steps, quint)[0]


def _check(spec: Path, mod: Module, adapter: Adapter, name: str, steps: list[Step], quint: str,
           probes: Sequence[str] = ()) -> tuple[Counterexample | None, ModelRun]:
    """The shrunk counterexample, if any, and the model run over the whole trace (with probes)."""
    k, full, _ = _compare(spec, mod, adapter, name, steps, quint, probes)
    if k is None:
        if full.invalid_at is not None:
            raise QuintError(f"{name}: the model rejects step {full.invalid_at + 1} of this trace")
        return None, full
    original = len(steps)
    steps = shrink(steps[: k + 1], lambda candidate: _compare(spec, mod, adapter, name, candidate, quint)[0])
    k, run, observed = _compare(spec, mod, adapter, name, steps, quint)
    if k is None or k != len(steps) - 1:
        raise Unreproducible(f"{name}: the mismatch did not reproduce on replay (is the adapter deterministic?)")
    unknown = unknown_tags(observation_type(mod), observed[k])
    return Counterexample(name, original, steps, run.states[: k + 1], observed[: k + 1], unknown), full


def _nondeterminism(mod: Module, adapter: Adapter, name: str, steps: list[Step]) -> Finding | None:
    first, second = _observe(mod, adapter, name, steps), _observe(mod, adapter, name, steps)
    for k, (a, b) in enumerate(zip(first, second)):
        if canonical(a) != canonical(b):
            return Finding("nondeterministic", f"{name} step {k + 1} {steps[k].action}",
                           f"first {canonical(a)} != second {canonical(b)} (same steps after reset)")
    return None


def _key(cx: Counterexample) -> str:
    return canonical([[s.action, _args(s)] for s in cx.steps])


@dataclass
class StatefulResult:
    counterexamples: list[Counterexample]
    unstable: list[Finding]   # traces whose replay after reset observed something else
    reached: dict[str, int]   # Witness_* -> compared traces in which it held at some step
    checked: int              # traces compared; unstable ones are not
    searched: int = 0         # model samples spent per unreached Witness_* (0: no search ran)
    found: dict[str, Path] = field(default_factory=dict)  # Witness_* -> the searched trace that reached it
    uncompared: dict[str, Path] = field(default_factory=dict)  # Witness_* -> searched trace that did not count
    steps: dict[str, int] = field(default_factory=dict)  # action name as Quint records it -> steps compared
    replayed: set[str] = field(default_factory=set)      # the model's actions that replayed those steps
    examples: list[str] = field(default_factory=list)    # Example_* compared

    def unexercised(self) -> list[Finding]:
        # Witness_* only shows the spec can reach a path; the generated traces may still never take it,
        # and then a clean conform says nothing about that path.
        out = []
        for w, n in sorted(self.reached.items()):
            if n:
                continue
            if w in self.uncompared:
                why = f"; the trace searched for it ({self.uncompared[w].name}) did not count (see other findings)"
                fix = "fix the adapter"
            elif self.searched:
                why = f" and {self.searched} model samples found no trace to it"
                fix = "raise --max-steps or --search-samples"
            else:
                why, fix = "", "raise --traces or --max-steps"
            out.append(Finding("unexercised", w, f"held in none of the {self.checked} traces compared{why}: "
                               f"conform checked nothing on this path ({fix})"))
        return out


def stateful_findings(spec: Path, mod: Module, adapter: Adapter, traces: list[Path],
                      quint: str = "quint", result: StatefulResult | None = None,
                      named: Sequence[tuple[str, list[Step]]] = ()) -> StatefulResult:
    """Compare each trace, then each of `named` (the spec's examples); with `result`, add to it (counterexamples
    stay unique by their steps)."""
    probes = witnesses(mod)
    if result is None:
        result = StatefulResult([], [], dict.fromkeys(probes, 0), 0)
    seen = {_key(cx) for cx in result.counterexamples}
    runs = [(path.name.removesuffix(".itf.json"), load_steps(path)) for path in traces] + list(named)
    for name, steps in runs:
        nd = _nondeterminism(mod, adapter, name, steps)
        if nd is not None:  # shrinking assumes replay is deterministic
            result.unstable.append(nd)
            continue
        try:
            cx, full = _check(spec, mod, adapter, name, steps, quint, probes)
        except Unreproducible:
            result.unstable.append(Finding("nondeterministic", name, "the mismatch did not reproduce while shrinking"))
            continue
        result.checked += 1
        for s in steps:
            result.steps[s.action] = result.steps.get(s.action, 0) + 1
            result.replayed.add(target(mod, s))
        if name.startswith("Example_"):
            result.examples.append(name)
        for w in probes:
            result.reached[w] += any(p[w] is True for p in full.probes)
        if cx is not None and _key(cx) not in seen:
            seen.add(_key(cx))
            result.counterexamples.append(cx)
    return result


def search_unreached(spec: Path, mod: Module, adapter: Adapter, result: StatefulResult, samples: int,
                     max_steps: int, seed: int, outdir: Path, quint: str = "quint") -> StatefulResult:
    """For each Witness_* no trace reached, search the model for a trace that does and compare it too.

    Random traces seldom take a deep path; the model can try many more runs than the adapter could
    replay. The trace counts as reaching the witness only if replaying it on the model shows the
    witness holding, as for every other trace: what Quint reports is not taken on trust.
    """
    if samples <= 0:
        return result
    result.searched = samples
    for w in sorted(result.reached):
        if result.reached[w]:  # never searched, or reached by a trace searched for an earlier witness
            continue
        path = search_trace(spec, mod.name, w, samples, max_steps, seed, outdir / f"search-{w}.itf.json", quint)
        if path is None:
            continue
        stateful_findings(spec, mod, adapter, [path], quint, result)
        if result.reached[w]:
            result.found[w] = path
        else:  # nondeterministic on replay, or the witness did not hold when the model replayed it
            result.uncompared[w] = path
    return result
