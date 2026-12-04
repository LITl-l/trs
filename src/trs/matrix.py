"""Axiomatic-design matrix derived from the IR (ADR 0007)."""

from dataclasses import dataclass

from trs.quint.ir import Module, docs, input_factors, match_branches, refs
from trs.tags import parse_tags


@dataclass
class Matrix:
    columns: list[str]
    rows: list[tuple[str, frozenset[str]]]
    warnings: list[str]

    def render(self) -> str:
        lines = ["row\t" + "\t".join(self.columns)]
        for name, used in self.rows:
            lines.append(name + "\t" + "\t".join("X" if c in used else "." for c in self.columns))
        if self.warnings:
            lines.append("")
            lines += [f"warning: {w}" for w in self.warnings]
        return "\n".join(lines)


def build_matrix(mod: Module, max_refs: int = 4) -> Matrix:
    tags = {name: parse_tags(doc) for name, doc in docs(mod).items()}
    factors = input_factors(mod)
    columns = [f"in.{f}" for f in sorted(factors)] + [f"st.{v}" for v in sorted(mod.vars)]
    memo: dict[str, frozenset[str]] = {}

    rows: list[tuple[str, frozenset[str]]] = []
    for which in ("pre", "post"):
        if which in mod.defs:
            rows += [(f"{which}:{ctor}", refs(mod, body, memo)) for ctor, body in match_branches(mod.defs[which])]
    for d in mod.decls:
        name = d.name
        if d.kind != "def":
            continue
        is_rule = d.qualifier in ("pureval", "val") and "rule" in tags.get(name, {})
        if name.startswith(("Inv_", "Witness_")) or is_rule:
            rows.append((name, refs(mod, d.node, memo)))

    used = frozenset[str]().union(*(r for _, r in rows))
    warnings: list[str] = []
    for field, typename in sorted(factors.items()):
        if f"in.{field}" not in used and "coverage" not in tags.get(typename or "", {}):
            warnings.append(
                f"factor {field} is referenced by no AC, rule, invariant or witness "
                f"(add `@coverage all` to the docstring of {typename} if it exists only for coverage)"
            )
    for var in sorted(mod.vars):
        if f"st.{var}" not in used:
            warnings.append(f"state variable {var} is referenced by no AC, rule, invariant or witness")
    for name, used_by_row in rows:
        if len(used_by_row) > max_refs:
            warnings.append(
                f"{name} references {len(used_by_row)} columns (> {max_refs}); "
                "consider splitting it or introducing a derived factor"
            )
    return Matrix(columns, rows, warnings)
