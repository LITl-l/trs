"""A read-only view of `quint compile --target json`."""

import json
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from trs.errors import QuintError
from trs.jsondata import Json, JsonObject, arr, obj, opt_text, text


def load_ir(spec: Path, quint: str = "quint") -> JsonObject:
    # quint cuts its stdout at the 64 KiB pipe buffer when it exits, so the IR goes through a file.
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "ir.json"
        proc = subprocess.run(
            [quint, "compile", "--target", "json", "--out", str(out), str(spec)], capture_output=True, text=True
        )
        if proc.returncode != 0:
            raise QuintError(f"quint compile failed for {spec}:\n{_compile_errors(proc, out)}")
        try:
            return obj(json.loads(out.read_text()))
        except (OSError, ValueError) as e:
            raise QuintError(f"quint compile wrote no usable IR for {spec}: {e}") from e


def _compile_errors(proc: subprocess.CompletedProcess[str], out: Path) -> str:
    # quint 0.33.1 reports type/name errors only in the --out file; stdout and stderr stay empty.
    msgs: list[str] = []
    try:
        msgs = [str(e.get("explanation", e)) if isinstance(e, dict) else str(e)
                for e in arr(json.loads(out.read_text()), "errors")]
    except (OSError, ValueError):
        pass
    return "\n".join(msgs) or proc.stderr.strip() or proc.stdout.strip() or "(no message from quint)"


@dataclass(frozen=True)
class Decl:
    """One IR declaration: the fields trs reads, and the raw node for walking expressions and types."""
    kind: str
    name: str
    qualifier: str | None
    doc: str
    node: JsonObject

    @staticmethod
    def of(node: Json) -> "Decl":
        o = obj(node)
        return Decl(text(o, "kind"), opt_text(o, "name") or "", opt_text(o, "qualifier"), opt_text(o, "doc") or "", o)

    def params(self) -> list[str]:
        """Parameter names of an operator definition (none for a plain value)."""
        ps = obj(self.node, "expr").get("params")
        return [] if ps is None else [text(p, "name") for p in arr(ps)]


@dataclass
class Module:
    name: str
    doc: str
    decls: list[Decl]
    types: JsonObject = field(default_factory=dict)  # IR `types`: declaration id -> inferred type scheme

    def type_of(self, decl: Decl) -> JsonObject:
        """The inferred type of a declaration, aliases expanded."""
        scheme = self.types.get(str(decl.node.get("id")))
        if scheme is None:
            raise QuintError(f"the IR has no inferred type for {decl.name!r}")
        return obj(scheme, "type")

    @property
    def defs(self) -> dict[str, Decl]:
        return {d.name: d for d in self.decls if d.kind == "def"}

    @property
    def vars(self) -> list[str]:
        return [d.name for d in self.decls if d.kind == "var"]

    @property
    def typedefs(self) -> dict[str, Decl]:
        return {d.name: d for d in self.decls if d.kind == "typedef"}


def module_of(ir: JsonObject, name: str) -> Module:
    mods = [obj(m) for m in arr(ir, "modules")]
    chosen = next((m for m in mods if m.get("name") == name), None)
    if chosen is None:
        raise QuintError(f"no module {name!r} in the spec (available: {', '.join(text(m, 'name') for m in mods)}); pass --main")
    return Module(text(chosen, "name"), opt_text(chosen, "doc") or "", [Decl.of(d) for d in arr(chosen, "declarations")],
                  obj(ir.get("types") or {}))


def constructor_types(mod: Module) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, td in mod.typedefs.items():
        t = td.node.get("type")
        if isinstance(t, dict) and t.get("kind") == "sum":
            for f in arr(t, "fields", "fields"):
                out[text(f, "fieldName")] = name
    return out


def docs(mod: Module) -> dict[str, str]:
    # quint 0.33.1 attaches a sum type's docstring to its last constructor.
    ctor = constructor_types(mod)
    out: dict[str, str] = {}
    for d in mod.decls:
        if d.doc:
            target = ctor.get(d.name, d.name) if d.kind == "def" else d.name
            out[target] = (out.get(target, "") + "\n" + d.doc).strip()
    return out


def input_factors(mod: Module, typename: str = "Input") -> dict[str, str | None]:
    ctor = constructor_types(mod)
    if typename not in mod.typedefs:
        raise QuintError(f"module {mod.name} defines no `type {typename}` (the factor record trs reads)")
    out: dict[str, str | None] = {}
    for f in arr(mod.typedefs[typename].node, "type", "fields", "fields"):
        ft = obj(f, "fieldType")
        ctors = arr(ft, "fields", "fields") if ft.get("kind") == "sum" else []
        out[text(f, "fieldName")] = ctor.get(text(ctors[0], "fieldName")) if ctors else opt_text(ft, "name")
    return out


def _walk(node: Json) -> Iterator[JsonObject]:
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def names(node: Json) -> set[str]:
    """Every definition, variable, parameter and operator the expressions in `node` mention."""
    return {text(n, "opcode") if n.get("kind") == "app" else text(n, "name")
            for n in _walk(node) if n.get("kind") in ("app", "name")}


def refs(mod: Module, node: Json, memo: dict[str, frozenset[str]] | None = None,
         _stack: set[str] | None = None) -> frozenset[str]:
    memo = {} if memo is None else memo
    stack: set[str] = set() if _stack is None else _stack
    defs, variables = mod.defs, set(mod.vars)
    out: set[str] = set()
    for n in _walk(node):
        kind = n.get("kind")
        if kind == "app" and n.get("opcode") == "field":
            out.add("in." + text(n, "args", 1, "value"))
            continue
        callee = opt_text(n, "opcode") if kind == "app" else opt_text(n, "name") if kind == "name" else None
        if callee is None:
            continue
        if kind == "name" and callee in variables:
            out.add("st." + callee)
        elif callee in defs and callee not in stack:
            if callee not in memo:
                stack.add(callee)
                memo[callee] = refs(mod, defs[callee].node, memo, stack)
                stack.discard(callee)
            out |= memo[callee]
    return frozenset(out)


def match_branches(decl: Decl) -> list[tuple[str, Json]]:
    for n in _walk(decl.node):
        if n.get("kind") == "app" and n.get("opcode") == "matchVariant":
            args = arr(n, "args")
            return [(text(args[k], "value"), args[k + 1]) for k in range(1, len(args), 2)]
    return []
