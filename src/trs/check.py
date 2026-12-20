"""Design findings for a Quint spec (ADR 0002 / 0003)."""

import re
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from trs.cube import compress
from trs.errors import QuintError
from trs.model import observed_vars, resolve, state_vars
from trs.quint.ir import Module, docs
from trs.quint.itf import Step, generate_traces, load_trace
from trs.quint.repl import evaluate
from trs.quint.values import QSet, Value, canonical, parse, render, to_json
from trs.tags import parse_tags


@dataclass(frozen=True)
class Finding:
    kind: str
    subject: str
    detail: str = ""

    def line(self) -> str:
        return f"[{self.kind}] {self.subject}" + (f": {self.detail}" if self.detail else "")


_MATCHING = "ACS.filter(ac => pre(ac, i))"
_EXPRS = [
    "ALL_INPUTS",
    f"ALL_INPUTS.filter(i => {_MATCHING}.size() == 0)",
    f"ALL_INPUTS.filter(i => {_MATCHING}.size() > 1).map(i => (i, {_MATCHING}.map(ac => acId(ac))))",
    "ACS.filter(ac => not(ALL_INPUTS.exists(i => pre(ac, i)))).map(ac => acId(ac))",
    "ACS.map(ac => acId(ac))",
]


def _items(v: Value, what: str) -> list[Value]:
    if not isinstance(v, QSet):
        raise QuintError(f"{what} must be a Set, got {render(v)[:200]}")
    return v.items


def _str(v: Value, what: str) -> str:
    if not isinstance(v, str):
        raise QuintError(f"{what} must be a str, got {render(v)[:200]}")
    return v


def _row(record: Value) -> dict[str, str]:
    if not isinstance(record, dict):
        raise QuintError(f"ALL_INPUTS must be a Set of records, got {render(record)[:200]}")
    return {k: render(v) for k, v in record.items()}


def _overlap(pair: Value) -> tuple[dict[str, str], list[str]]:
    if not (isinstance(pair, tuple) and len(pair) == 2):
        raise QuintError(f"an overlap must be (input, AC ids), got {render(pair)[:200]}")
    return _row(pair[0]), sorted(_str(ac, "acId(ac)") for ac in _items(pair[1], "the overlapping AC ids"))


def _fmt(row: dict[str, str]) -> str:
    return "{" + ", ".join(f"{k}: {v}" for k, v in sorted(row.items())) + "}"


def _rule_names(mod: Module, tags: dict[str, dict[str, list[str]]]) -> list[str]:
    return [
        d.name for d in mod.decls
        if d.kind == "def" and d.qualifier == "pureval" and "rule" in tags.get(d.name, {})
    ]


@dataclass(frozen=True)
class StaticFacts:
    """What the static checks looked at, for `trs report` (ADR 0016)."""
    inputs: int            # |ALL_INPUTS|
    acs: list[str]         # acId of every AC
    rules: dict[str, str]  # the `pure val` of each @rule -> its rule id


def static_findings(spec: Path, mod: Module, quint: str = "quint") -> list[Finding]:
    return static_check(spec, mod, quint)[0]


def static_check(spec: Path, mod: Module, quint: str = "quint") -> tuple[list[Finding], StaticFacts]:
    tags = {name: parse_tags(doc) for name, doc in docs(mod).items()}
    rules = _rule_names(mod, tags)
    n = len(_EXPRS)
    raw = evaluate(spec, mod.name, _EXPRS + rules, quint=quint)
    all_inputs, gaps, overlaps, vacuous, acs = (_items(parse(text), expr) for text, expr in zip(raw[:n], _EXPRS))

    domains: dict[str, set[str]] = {}
    for record in all_inputs:
        for k, v in _row(record).items():
            domains.setdefault(k, set()).add(v)

    found = [Finding("gap", _fmt(cube), "no AC applies") for cube in compress([_row(r) for r in gaps], domains)]
    found += [
        Finding("overlap", _fmt(row), ", ".join(acs))
        for row, acs in sorted((_overlap(p) for p in overlaps), key=lambda p: _fmt(p[0]))
    ]
    found += [Finding("vacuous", ac, "pre is never true") for ac in sorted(_str(v, "acId(ac)") for v in vacuous)]
    ids: dict[str, str] = {}
    for name, text in zip(rules, raw[n:]):
        words = tags[name]["rule"][0].split()
        if not words:
            raise QuintError(f"{name}: @rule needs a rule id (@rule R-01 ...)")
        ids[name] = words[0]
        if parse(text) is not True:
            found.append(Finding("rule", name, f"{words[0]} does not hold"))
    facts = StaticFacts(len(all_inputs), sorted(_str(ac, "acId(ac)") for ac in acs), ids)
    return found, facts


@dataclass(frozen=True)
class Verdict:
    outcome: str              # holds | violated | deadlock
    steps: int | None = None  # deadlock: the steps every path takes before none can go on (-1: init has no state)


_STEP = re.compile(r"^Step (\d+):", re.MULTILINE)


def verify(spec: Path, main: str, invariant: str, max_steps: int, quint: str = "quint", timeout: float = 600) -> Verdict:
    """Apalache on one invariant. A deadlock is not a violation: it means no path is `max_steps` long, and Apalache
    reports it with the same `[violation]` (ADR 0013)."""
    # Apalache writes _apalache-out/ into cwd, so run it in a throwaway directory.
    with tempfile.TemporaryDirectory() as tmp:
        proc = subprocess.run(
            [quint, "verify", str(spec.resolve()), "--main", main,
             "--max-steps", str(max_steps), "--invariant", invariant],
            capture_output=True, text=True, cwd=tmp, timeout=timeout,
        )
    out = proc.stdout + proc.stderr
    if proc.returncode == 0 and "[ok]" in out:
        return Verdict("holds")
    if "reached a deadlock" in out:
        steps = [int(n) for n in _STEP.findall(out)]
        return Verdict("deadlock", max(steps) - 1 if steps else None)  # Step 0 is init
    if "[violation]" in out:
        return Verdict("violated")
    raise QuintError(f"quint verify failed for {invariant!r} (exit {proc.returncode}):\n{out[-2000:]}")


def run_verify(spec: Path, main: str, invariant: str, max_steps: int, quint: str = "quint", timeout: float = 600) -> str:
    return verify(spec, main, invariant, max_steps, quint, timeout).outcome


def dynamic_findings(spec: Path, mod: Module, max_steps: int = 10, quint: str = "quint") -> list[Finding]:
    return dynamic_check(spec, mod, max_steps, quint)[0]


def dynamic_check(spec: Path, mod: Module, max_steps: int = 10,
                  quint: str = "quint") -> tuple[list[Finding], int | None]:
    """The findings, and the steps Inv_* and Witness_* were checked to (None: there are none; 0: init has no state).

    Inv_* and Witness_*, after two runs that show the results mean something (ADR 0013): the canary `false` must
    be violated (the checker evaluates invariants, and init has a state), and `true` must hold (some path is
    `max_steps` long, so the checks reach that depth)."""
    names = [d.name for d in mod.decls if d.kind == "def"]
    invariants = [n for n in names if n.startswith("Inv_")]
    witnesses = [n for n in names if n.startswith("Witness_")]
    if not (invariants or witnesses):
        return [], None
    # Sequential on purpose: Apalache's server binds a fixed port.
    canary = verify(spec, mod.name, "false", max_steps, quint)
    if canary.outcome == "holds":
        raise QuintError("canary: quint verify reports the invariant `false` as holding, so it does not check "
                         "invariants: Inv_* and Witness_* results would mean nothing")
    if canary.outcome == "deadlock":
        return [Finding("deadlock", "init", "init has no state: every Inv_* would hold and no Witness_* be reached")], 0
    depth = verify(spec, mod.name, "true", max_steps, quint)
    found: list[Finding] = []
    reach = max_steps
    if depth.outcome == "deadlock":
        reach = depth.steps if depth.steps is not None else 0
        found.append(Finding("deadlock", "step", f"no path takes {max_steps} steps: every one stops after "
                                                 f"{reach}, so Inv_* and Witness_* are checked only that far"))
    elif depth.outcome != "holds":
        raise QuintError(f"quint verify reports the invariant `true` as {depth.outcome}")
    for name in invariants:
        if run_verify(spec, mod.name, name, max_steps, quint) == "violated":  # a deadlock is reported above
            found.append(Finding("invariant", name, f"violated within {reach} steps"))
    for name in witnesses:
        if run_verify(spec, mod.name, f"not({name})", max_steps, quint) != "violated":
            found.append(Finding("witness", name, f"not reachable within {reach} steps"))
    return found, reach


def _show(v: Value) -> str:
    return canonical(to_json(v))


def replay_findings(spec: Path, mod: Module, traces: int = 20, max_steps: int = 10, seed: int = 0,
                    quint: str = "quint") -> list[Finding]:
    """What `conform` would trip over in the stateful flow, found on the model alone.

    `conform` replays each generated step by the rule in README (step and action): an action whose
    parameters are the step's nondet picks. A spec can break that rule, or follow it and still have
    the replayed action land in another state than the one Quint generated (e.g. `init` hands
    `initWith` a value derived from a pick). Both surface in `conform` only, as a tool error or as a
    mismatch the implementation is not to blame for. Here the generated traces are replayed and every
    state variable compared with the trace's own state.
    """
    variables = state_vars(mod)
    if not variables:
        return []
    if not observed_vars(mod):
        return [Finding("unobserved", mod.name, f"no state variable is tagged @observe ({', '.join(variables)}): "
                        "conform will not compare the stateful flow")]
    with tempfile.TemporaryDirectory(prefix="trs-") as tmp:
        loaded = [(p.name.removesuffix(".itf.json"), *load_trace(p))
                  for p in generate_traces(spec, mod.name, traces, max_steps, seed, Path(tmp), quint)]

    found: dict[tuple[str, tuple[str, ...]], Finding] = {}  # one finding per action and pick names

    def report(name: str, k: int, step: Step, detail: str) -> None:
        found.setdefault((step.action, tuple(sorted(step.picks))),
                         Finding("unreplayable", f"{name} step {k + 1} {step.action or '(unnamed)'}", detail))

    batch = []
    for name, steps, states in loaded:
        for k, step in enumerate(steps):
            if not step.action:  # Quint records no name for a branch of step written inline
                report(name, k, step, "this branch of step is not a named action, so conform cannot replay it")
                break
            try:
                resolve(mod, step)
            except QuintError as e:
                report(name, k, step, str(e))
                break
        else:
            batch.append((name, steps, states))

    # One REPL for every trace. Each trace starts with an init action, which assigns every variable; a
    # rejected action leaves the state as it was and the REPL goes on. The module's own init comes first
    # so that the variables are set even when the first trace's first step is rejected.
    exprs = ["init"]
    for _, steps, _ in batch:
        for step in steps:
            exprs += [resolve(mod, step), *variables]
    out = iter(evaluate(spec, mod.name, exprs, quint))
    if parse(next(out)) is not True:
        raise QuintError(f"{mod.name}: init is not enabled")
    stride = 1 + len(variables)
    for name, steps, states in batch:
        results = [[next(out) for _ in range(stride)] for _ in steps]
        for k, (step, (ok, *values), generated) in enumerate(zip(steps, results, states)):
            if parse(ok) is not True:
                report(name, k, step, f"the model rejects {resolve(mod, step)} in the state Quint generated")
                break
            replayed = dict(zip(variables, map(parse, values)))
            diff = [v for v in variables if _show(replayed[v]) != _show(generated[v])]
            if diff:
                report(name, k, step, f"{resolve(mod, step)} leaves "
                       + ", ".join(f"{v} = {_show(replayed[v])}" for v in diff) + "; the generated trace has "
                       + ", ".join(f"{v} = {_show(generated[v])}" for v in diff))
                break
    return list(found.values())
