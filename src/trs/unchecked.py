"""Definitions that look like checks but that no check reads (ADR 0017).

trs finds its checks by name and docstring tag. A condition whose name is off (`inv_X`, `InvX`) is an ordinary
definition to it, so without this it is skipped and `check` reports 0 findings, even when the condition is false.
"""

from trs.check import Finding
from trs.examples import PREFIXES
from trs.quint.ir import Decl, Module, docs, names
from trs.tags import parse_tags

VERIFIED = ("Inv_", "Witness_")
RUN = tuple(PREFIXES)  # Example_, Twin_


def _why(mod: Module, d: Decl, tags: dict[str, list[str]], used: bool) -> str | None:
    """Why no check reads `d`, or None if one does or `d` does not look like a check."""
    if d.name.startswith(VERIFIED + RUN):
        return None  # read by dynamic_findings / example_findings, which also report a wrong form
    if "rule" in tags:
        return None if d.qualifier == "pureval" else (
            "@rule is evaluated only on a `pure val`: declare it so, or name a condition on the state Inv_*")
    if used:
        return None
    if d.qualifier == "run":
        # `quint test` runs *Test by default: such a run is the author's own test, not a misnamed example.
        return None if d.name.endswith("Test") else (
            "trs runs only Example_* and Twin_*: rename it (or end its name in Test if `quint test` runs it)")
    if d.qualifier in ("val", "pureval") and mod.type_of(d).get("kind") == "bool":
        return ("no check or definition reads this condition: name it Inv_* or Witness_*, tag a `pure val` with "
                "@rule, or remove it")
    return None


def unchecked_findings(mod: Module) -> list[Finding]:
    """Found by use, not by likeness to a prefix: a condition nothing reads is unchecked whatever its name is."""
    defs = [d for d in mod.decls if d.kind == "def" and "::" not in d.name]  # q::init etc. are generated
    tags = {name: parse_tags(doc) for name, doc in docs(mod).items()}
    uses = {d.name: names(d.node) for d in defs}
    found: list[Finding] = []
    for d in defs:
        used = any(d.name in read for name, read in uses.items() if name != d.name)
        why = _why(mod, d, tags.get(d.name, {}), used)
        if why:
            found.append(Finding("unchecked", d.name, why))
    return sorted(found, key=lambda f: f.subject)
