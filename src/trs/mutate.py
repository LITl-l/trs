"""`trs mutate`: which parts of the spec no check pins down (ADR 0015).

Each mutant changes one thing a person owns in the spec: an AC's answer (`post`), one condition of an AC
(`pre`), or one state update in an action. If `trs check` reports nothing new for it, no rule, example, twin or
(with --verify) invariant or witness depends on that part: the spec states it, but nothing would notice it change.
The mutants are made on the source text by trs's naming rules; those that are not valid Quint are skipped.
"""

import re
import tempfile
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path

from trs.check import Finding, dynamic_findings, static_findings
from trs.errors import QuintError
from trs.examples import example_findings
from trs.model import actions, state_vars
from trs.protocol import Sum, type_of
from trs.quint.ir import Module, load_ir, module_of
from trs.jsondata import Json, obj

_OPEN, _CLOSE = "([{", ")]}"


@dataclass(frozen=True)
class Mutant:
    line: int
    what: str     # e.g. "post BasicSaved: Saved -> KeptWithError"
    source: str   # the whole mutated spec


@dataclass
class Report:
    mutants: int = 0
    invalid: list[Mutant] = field(default_factory=list)              # not valid Quint: skipped
    killed: list[tuple[Mutant, list[str]]] = field(default_factory=list)  # with the kinds of the new findings
    stopped: list[tuple[Mutant, str]] = field(default_factory=list)  # the check failed on it: noticed
    survived: list[Mutant] = field(default_factory=list)


def _skip(src: str, i: int) -> int:
    """The index after a string or a line comment starting at i, or i itself."""
    if src.startswith("//", i):
        end = src.find("\n", i)
        return len(src) if end < 0 else end
    if src[i] == '"':
        j = i + 1
        while j < len(src) and src[j] != '"':
            j += 2 if src[j] == "\\" else 1
        return min(j + 1, len(src))
    return i


def _blank(src: str) -> str:
    """src with strings and line comments turned into spaces: the same positions, for searching code only."""
    out, i = [], 0
    while i < len(src):
        j = _skip(src, i)
        if j == i:
            out.append(src[i])
            i += 1
        else:
            out.append("".join(c if c == "\n" else " " for c in src[i:j]))
            i = j
    return "".join(out)


def _block(src: str, start: int) -> tuple[int, int]:
    """The span inside the brackets that open at `start`."""
    depth, i = 0, start
    while i < len(src):
        j = _skip(src, i)
        if j != i:
            i = j
            continue
        if src[i] in _OPEN:
            depth += 1
        elif src[i] in _CLOSE:
            depth -= 1
            if depth == 0:
                return start + 1, i
        i += 1
    raise QuintError("unbalanced brackets in the spec")


def _top_level(src: str, lo: int, hi: int, at: Callable[[int], int]) -> list[tuple[int, int]]:
    """Split src[lo:hi] where `at(i)` gives a separator's length (0: none) outside brackets and strings."""
    parts, depth, i, start = [], 0, lo, lo
    while i < hi:
        j = _skip(src, i)
        if j != i:
            i = j
            continue
        c = src[i]
        if c in _OPEN:
            depth += 1
        elif c in _CLOSE:
            depth -= 1
        elif depth == 0 and (n := at(i)):
            parts.append((start, i))
            i = start = i + n
            continue
        i += 1
    parts.append((start, hi))
    return parts


def _strip(src: str, span: tuple[int, int]) -> tuple[int, int]:
    lo, hi = span
    while lo < hi and src[lo].isspace():
        lo += 1
    while hi > lo and src[hi - 1].isspace():
        hi -= 1
    return lo, hi


def _arms(src: str, name: str) -> list[tuple[str, tuple[int, int]]]:
    """The arms of `pure def name(...) = match ... { | A => rhs ... }`: each AC and the span of its right side."""
    code = _blank(src)
    m = re.search(rf"\bdef\s+{name}\s*\(", code)
    if m is None:
        return []
    k = code.find("match", m.end())
    brace = code.find("{", k) if k >= 0 else -1
    if brace < 0:
        return []
    lo, hi = _block(src, brace)
    arms = []
    for span in _top_level(src, lo, hi, lambda i: 1 if src[i] == "|" else 0):
        a, b = _strip(src, span)
        arrow = code.find("=>", a, b)
        if arrow < 0:
            continue
        arms.append((src[a:arrow].strip(), _strip(src, (arrow + 2, b))))
    return arms


def _line(src: str, i: int) -> int:
    return src.count("\n", 0, i) + 1


def _replace(src: str, span: tuple[int, int], text: str) -> str:
    return src[: span[0]] + text + src[span[1]:]


def _post_mutants(src: str, mod: Module) -> list[Mutant]:
    if "post" not in mod.defs:
        return []
    res = type_of(obj(mod.type_of(mod.defs["post"]), "res"), mod)
    if not isinstance(res, Sum):
        return []
    tags = [n for n, p in res.ctors if p is None]
    out = []
    for ac, span in _arms(src, "post"):
        old = src[span[0]:span[1]]
        if old not in tags:
            continue
        out += [Mutant(_line(src, span[0]), f"post {ac}: {old} -> {new}", _replace(src, span, new))
                for new in tags if new != old]
    return out


def _pre_mutants(src: str) -> list[Mutant]:
    out = []
    for ac, span in _arms(src, "pre"):
        def sep(i: int) -> int:
            hit = re.match(r"\s+and\s+", src[i:span[1]])
            return hit.end() if hit and src[i].isspace() else 0
        conjuncts = [_strip(src, p) for p in _top_level(src, span[0], span[1], sep)]
        if len(conjuncts) < 2:
            continue
        for k, c in enumerate(conjuncts):
            rest = " and ".join(src[a:b] for j, (a, b) in enumerate(conjuncts) if j != k)
            out.append(Mutant(_line(src, c[0]), f"pre {ac}: without `{src[c[0]:c[1]]}`", _replace(src, span, rest)))
    return out


def _init_actions(mod: Module) -> set[str]:
    """`init` and the actions it calls: dropping an update there leaves a variable without a value."""
    known = actions(mod)
    found, todo = set(), ["init"]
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


def _update_mutants(src: str, mod: Module) -> list[Mutant]:
    variables, skip = set(state_vars(mod)), _init_actions(mod)
    code = _blank(src)
    starts = [(m.start(), m.group(1)) for m in re.finditer(r"\baction\s+(\w+)", code)]
    out = []
    for m in re.finditer(r"\b(\w+)'\s*=(?!=)\s*", code):
        var = m.group(1)
        enclosing = next((a for pos, a in reversed(starts) if pos < m.start()), None)
        if var not in variables or enclosing is None or enclosing in skip:
            continue
        span = _strip(src, (m.end(), _expr_end(src, m.end())))
        expr = src[span[0]:span[1]]
        if not expr or expr == var:
            continue
        shown = " ".join(expr.split())
        shown = shown if len(shown) <= 60 else shown[:57] + "..."
        out.append(Mutant(_line(src, m.start()), f"{enclosing}: {var}' = {var} instead of `{shown}`",
                          _replace(src, span, var)))
    return out


def _expr_end(src: str, i: int) -> int:
    """Where the expression starting at i ends: a comma or line end outside brackets, or a bracket it did not open."""
    depth = 0
    while i < len(src):
        j = _skip(src, i)
        if j != i:
            i = j
            continue
        c = src[i]
        if c in _OPEN:
            depth += 1
        elif c in _CLOSE:
            if depth == 0:
                return i
            depth -= 1
        elif depth == 0 and c in ",\n":
            return i
        i += 1
    return i


def mutants(src: str, mod: Module) -> list[Mutant]:
    return _post_mutants(src, mod) + _pre_mutants(src) + _update_mutants(src, mod)


def _findings(spec: Path, mod: Module) -> list[Finding]:
    return static_findings(spec, mod) + example_findings(spec, mod)


def _new(found: list[Finding], baseline: list[Finding]) -> list[Finding]:
    return [f for f in found if f not in baseline]


def _try(spec: Path, main: str, m: Mutant, baseline: list[Finding]) -> tuple[str, list[str] | str]:
    with tempfile.TemporaryDirectory(prefix="trs-mutant-") as tmp:
        path = Path(tmp) / spec.name
        path.write_text(m.source, encoding="utf-8")
        try:
            mod = module_of(load_ir(path), main)
        except QuintError:
            return "invalid", ""
        try:
            new = _new(_findings(path, mod), baseline)
        except (QuintError, OSError, ValueError, KeyError) as e:
            return "stopped", str(e).splitlines()[0][:200]
    return ("killed", sorted({f.kind for f in new})) if new else ("survived", [])


def mutate(spec: Path, mod: Module, jobs: int = 4, verify: bool = False, max_steps: int = 10) -> Report:
    src = spec.read_text(encoding="utf-8")
    baseline = _findings(spec, mod)
    todo = mutants(src, mod)
    report = Report(len(todo))
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        results = list(pool.map(lambda m: _try(spec, mod.name, m, baseline), todo))
    survivors = []
    for m, (outcome, detail) in zip(todo, results):
        if outcome == "invalid":
            report.invalid.append(m)
        elif outcome == "stopped":
            report.stopped.append((m, str(detail)))
        elif outcome == "killed":
            report.killed.append((m, list(detail)))
        else:
            survivors.append(m)
    if verify and survivors:
        base_dyn = dynamic_findings(spec, mod, max_steps)
        for m in survivors:  # sequential: Apalache's server binds a fixed port
            with tempfile.TemporaryDirectory(prefix="trs-mutant-") as tmp:
                path = Path(tmp) / spec.name
                path.write_text(m.source, encoding="utf-8")
                try:
                    new = _new(dynamic_findings(path, module_of(load_ir(path), mod.name), max_steps), base_dyn)
                except (QuintError, OSError, ValueError, KeyError) as e:
                    report.stopped.append((m, str(e).splitlines()[0][:200]))
                    continue
            if new:
                report.killed.append((m, sorted({f.kind for f in new})))
            else:
                report.survived.append(m)
    else:
        report.survived = survivors
    return report
