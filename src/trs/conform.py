"""Conformance: compare the adapter's observations with the model, which stays the only oracle."""

from pathlib import Path

from trs.adapter import Adapter
from trs.check import Finding
from trs.errors import QuintError
from trs.quint.ir import Module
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
        if observed != expected:
            found.append(Finding("mismatch", f"case {canonical(inp)}",
                                 f"oracle {canonical(expected)} != observed {canonical(observed)}"))
    return found
