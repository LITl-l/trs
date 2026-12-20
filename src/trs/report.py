"""`trs report`: what `check` and `conform` established, in four parts (ADR 0016).

`check --json` and `conform --json` write what they looked at and what they found; this module reads those
records back against the spec and says what was checked on the spec, what was compared with the implementation,
what both took for granted, and what neither looked at. A record made from another version of the spec is refused.
"""

import hashlib
import json
from collections.abc import Iterable
from pathlib import Path

from trs.check import Finding, StaticFacts
from trs.conform import StatefulResult
from trs.jsondata import Json, JsonObject, ShapeError, at, obj
from trs.model import actions, observed_vars, reached_actions, state_vars, witnesses
from trs.quint.ir import Module, docs

FORMAT = 1


def _base(kind: str, spec: Path, mod: Module) -> JsonObject:
    return {"trs": kind, "format": FORMAT, "spec": spec.name, "module": mod.name,
            "sha256": hashlib.sha256(spec.read_bytes()).hexdigest()}


def _findings(found: Iterable[Finding]) -> list[Json]:
    return [{"kind": f.kind, "subject": f.subject, "detail": f.detail} for f in found]


def check_record(spec: Path, mod: Module, found: list[Finding], facts: StaticFacts, *, max_steps: int, verify: bool,
                 reach: int | None, replay_traces: int) -> JsonObject:
    return _base("check", spec, mod) | {
        "options": {"max_steps": max_steps, "verify": verify, "replay_traces": replay_traces},
        "inputs": facts.inputs,
        "acs": list[Json](facts.acs),
        "rules": dict[str, Json](facts.rules),
        "reach": reach,
        "findings": _findings(found),
    }


def conform_record(spec: Path, mod: Module, found: list[Finding], *, traces: int, max_steps: int, seed: int,
                   search_samples: int, sandbox: str, inputs: int | None,
                   result: StatefulResult | None) -> JsonObject:
    stateful: Json = None
    if result is not None:
        stateful = dict[str, Json]({
            "compared": result.checked,
            "reached": dict[str, Json](result.reached),
            "searched": {w: p.name for w, p in sorted(result.found.items())},
            "examples": list[Json](result.examples),
            "steps": dict[str, Json](sorted(result.steps.items())),
            "replayed": list[Json](sorted(result.replayed)),
        })
    return _base("conform", spec, mod) | {
        "options": {"traces": traces, "max_steps": max_steps, "seed": seed, "search_samples": search_samples,
                    "sandbox": sandbox},
        "inputs": inputs,
        "stateful": stateful,
        "findings": _findings(found),
    }


def write_record(path: Path, record: JsonObject) -> None:
    path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def load_record(path: Path, kind: str, spec: Path, mod: Module) -> JsonObject:
    try:
        record = obj(json.loads(path.read_text(encoding="utf-8")))
    except json.JSONDecodeError as e:
        raise ValueError(f"{path}: not JSON ({e})") from None
    if record.get("trs") != kind or record.get("format") != FORMAT:
        raise ValueError(f"{path}: not a `trs {kind} --json` record (format {FORMAT})")
    if record.get("module") != mod.name:
        raise ValueError(f"{path}: a record of module {record.get('module')!r}, not {mod.name!r}")
    if record.get("sha256") != hashlib.sha256(spec.read_bytes()).hexdigest():
        raise ValueError(f"{path}: made from another version of {spec.name}: run `trs {kind}` again")
    return record


def _int(j: Json, *path: str) -> int:
    v = at(j, *path)
    if not isinstance(v, int) or isinstance(v, bool):
        raise ShapeError(f"expected an integer at {list(path)}")
    return v


def _strs(j: Json) -> list[str]:
    return [v for v in j if isinstance(v, str)] if isinstance(j, list) else []


def _found(record: JsonObject | None) -> list[Finding]:
    if record is None:
        return []
    items = at(record, "findings")
    if not isinstance(items, list):
        raise ShapeError("expected a list at ['findings']")
    out = []
    for f in items:
        o = obj(f)
        out.append(Finding(str(o.get("kind")), str(o.get("subject")), str(o.get("detail") or "")))
    return out


def _names(items: Iterable[str]) -> str:
    return ", ".join(items)


def _declared(mod: Module, prefix: str) -> list[str]:
    return sorted(d.name for d in mod.decls if d.kind == "def" and d.name.startswith(prefix))


def _check_part(mod: Module, check: JsonObject, found: list[Finding]) -> tuple[list[str], list[str], list[str]]:
    """Checked, assumed and not covered, from a check record."""
    flagged = {(f.kind, f.subject) for f in found}
    kinds = {f.kind for f in found}
    checked, assumed, uncovered = [], [], []
    inputs, acs = _int(check, "inputs"), _strs(at(check, "acs"))
    if not kinds & {"gap", "overlap", "vacuous"}:
        checked.append(f"Decision table: each of the {inputs} inputs in ALL_INPUTS matches exactly one AC, "
                       f"and each of the {len(acs)} ACs matches some input")
    rules = obj(check, "rules")
    held = [f"{rid} ({name})" for name, rid in sorted(rules.items()) if ("rule", name) not in flagged]
    if held:
        checked.append(f"Rules hold for every input: {_names(held)}")
    note = docs(mod).get("ALL_INPUTS", "").strip()
    assumed.append(f"The inputs are the {inputs} in ALL_INPUTS" + (f": {' '.join(note.split())}" if note else ""))

    invariants, wits = _declared(mod, "Inv_"), _declared(mod, "Witness_")
    if invariants or wits:
        if at(check, "options", "verify") is not True:
            uncovered.append(f"Inv_* and Witness_* on the spec (check ran with --no-verify): "
                             f"{_names(invariants + wits)}")
        else:
            reach = _int(check, "reach")
            ok_inv = [n for n in invariants if ("invariant", n) not in flagged]
            ok_wit = [n for n in wits if ("witness", n) not in flagged]
            if reach and ok_inv:
                checked.append(f"Invariants hold within {reach} steps: {_names(ok_inv)}")
            if reach and ok_wit:
                checked.append(f"Witnesses are reachable within {reach} steps: {_names(ok_wit)}")
            if reach:
                assumed.append(f"Inv_* and Witness_* were checked up to {reach} steps "
                               f"(--max-steps {_int(check, 'options', 'max_steps')}): a longer path is not seen")

    for prefix, kind, says in (("Example_", "example", "Examples hold"), ("Twin_", "twin", "Twins are rejected")):
        ok = [n for n in _declared(mod, prefix) if (kind, n) not in flagged]
        if ok:
            checked.append(f"{says}: {_names(ok)}")
    if state_vars(mod) and not kinds & {"unreplayable", "unobserved"}:
        checked.append(f"conform can replay the steps of generated traces on the model "
                       f"({_int(check, 'options', 'replay_traces')} traces up to "
                       f"{_int(check, 'options', 'max_steps')} steps)")
    return checked, assumed, uncovered


def _conform_part(mod: Module, conform: JsonObject, found: list[Finding]) -> tuple[list[str], list[str], list[str]]:
    """Compared, assumed and not covered, from a conform record."""
    subjects = [f.subject for f in found]
    compared, assumed, uncovered = [], [], []
    opts = obj(conform, "options")
    inputs = at(conform, "inputs")
    if isinstance(inputs, int) and not any(s.startswith("case ") for s in subjects):
        compared.append(f"Decision table: the implementation answers each of the {inputs} inputs as decide does, "
                        "asked twice in opposite orders")
    stateful = at(conform, "stateful")
    if isinstance(stateful, dict):
        observed = observed_vars(mod)
        examples = _strs(stateful.get("examples"))
        n = _int(stateful, "compared")
        k = len(examples)
        compared.append(f"State: {n} runs ({n - k} traces, {k} example{'' if k == 1 else 's'}) compared at "
                        f"every step on {_names(observed)}, each replayed twice after reset")
        steps = obj(stateful, "steps")
        if steps:
            compared.append("Steps sent: " + _names(f"{a} {c}" for a, c in sorted(steps.items())))
        reached = obj(stateful, "reached")
        held = [f"{w} {c}/{n}" for w, c in sorted(reached.items()) if isinstance(c, int) and c > 0]
        if held:
            compared.append(f"Witnesses held in compared runs: {_names(held)}")
        ok = [e for e in examples if not any(s == e or s.startswith(e + " ") for s in subjects)]
        if ok:
            compared.append(f"Examples compared: {_names(ok)}")
        assumed.append(f"The stateful flow is compared on {_int(opts, 'traces')} random traces of up to "
                       f"{_int(opts, 'max_steps')} steps (seed {_int(opts, 'seed')}) and the examples, "
                       "not on every path")
        assumed.append("The adapter reports the implementation's state as the observation correctly: conform "
                       "compares what it reports")
        hidden = [v for v in state_vars(mod) if v not in observed]
        if hidden:
            uncovered.append(f"State variables never compared with the implementation (no @observe): "
                             f"{_names(hidden)}")
        used = reached_actions(mod, _strs(stateful.get("replayed")))
        unused = sorted(a for a, params in actions(mod).items() if params and a not in used)
        if unused:
            uncovered.append(f"Actions with parameters that no compared step took, directly or through another "
                             f"action: {_names(unused)}")
    elif witnesses(mod) or observed_vars(mod):
        uncovered.append("The stateful flow (conform compared no traces)")
    if inputs is None and "decide" in mod.defs:
        uncovered.append("The decision table on the implementation (conform compared no inputs)")
    if opts.get("sandbox") == "off":
        assumed.append("The adapter ran outside the sandbox (--no-sandbox): it could read the spec and records")
    return compared, assumed, uncovered


def render(spec: Path, mod: Module, check: JsonObject | None, conform: JsonObject | None) -> str:
    check_found, conform_found = _found(check), _found(conform)
    if check is None and conform is None:
        raise ValueError("nothing to report: pass --check FILE and/or --conform FILE")
    lines = [f"# trs report: {mod.name} ({spec.name})", ""]

    def section(title: str, items: list[str], empty: str) -> None:
        lines.extend([f"## {title}", ""])
        lines.extend(f"- {i}" for i in items) if items else lines.append(empty)
        lines.append("")

    findings = [f"check: {f.line()}" for f in check_found] + [f"conform: {f.line()}" for f in conform_found]
    section(f"Findings ({len(findings)})", findings, "None.")
    checked: list[str] = []
    compared: list[str] = []
    assumed: list[str] = []
    uncovered: list[str] = []
    if check is not None:
        c, a, u = _check_part(mod, check, check_found)
        checked, assumed, uncovered = c, assumed + a, uncovered + u
    else:
        uncovered.append("The spec itself (no `trs check --json` record)")
    if conform is not None:
        c, a, u = _conform_part(mod, conform, conform_found)
        compared, assumed, uncovered = c, assumed + a, uncovered + u
    else:
        uncovered.append("The implementation (no `trs conform --json` record)")
    section("Checked on the spec (`trs check`)", checked, "Nothing.")
    section("Compared with the implementation (`trs conform`)", compared, "Nothing.")
    section("Assumed (nothing above checks these)", assumed, "Nothing.")
    section("Not covered", uncovered, "Nothing found.")
    if findings:
        lines.extend(["An item with a finding is listed under Findings only.", ""])
    return "\n".join(lines).rstrip() + "\n"
