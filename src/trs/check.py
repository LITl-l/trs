"""Design findings for a Quint spec (ADR 0002 / 0003)."""

from dataclasses import dataclass
from pathlib import Path

from trs.cube import compress
from trs.quint.ir import Module, docs
from trs.quint.repl import evaluate
from trs.quint.values import QSet, parse, render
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
]


def _row(record: dict) -> dict[str, str]:
    return {k: render(v) for k, v in record.items()}


def _fmt(row: dict[str, str]) -> str:
    return "{" + ", ".join(f"{k}: {v}" for k, v in sorted(row.items())) + "}"


def _rule_names(mod: Module, tags: dict[str, dict[str, list[str]]]) -> list[str]:
    return [
        d["name"] for d in mod.decls
        if d.get("kind") == "def" and d.get("qualifier") == "pureval" and "rule" in tags.get(d["name"], {})
    ]


def static_findings(spec: Path, mod: Module, quint: str = "quint") -> list[Finding]:
    tags = {name: parse_tags(doc) for name, doc in docs(mod).items()}
    rules = _rule_names(mod, tags)
    raw = evaluate(spec, mod.name, _EXPRS + rules, quint=quint)
    all_inputs, gaps, overlaps, vacuous = (parse(text) for text in raw[:4])
    assert isinstance(all_inputs, QSet)

    domains: dict[str, set[str]] = {}
    for record in all_inputs.items:
        for k, v in _row(record).items():
            domains.setdefault(k, set()).add(v)

    found = [Finding("gap", _fmt(cube), "no AC applies") for cube in compress([_row(r) for r in gaps.items], domains)]
    found += [
        Finding("overlap", _fmt(_row(record)), ", ".join(sorted(acs.items)))
        for record, acs in sorted(overlaps.items, key=lambda p: _fmt(_row(p[0])))
    ]
    found += [Finding("vacuous", ac, "pre is never true") for ac in sorted(vacuous.items)]
    for name, text in zip(rules, raw[4:]):
        if parse(text) is not True:
            rule_id = tags[name]["rule"][0].split()[0]
            found.append(Finding("rule", name, f"{rule_id} does not hold"))
    return found
