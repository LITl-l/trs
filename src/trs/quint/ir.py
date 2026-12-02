"""A read-only view of `quint compile --target json`."""

import json
import subprocess
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from trs.errors import QuintError


def load_ir(spec: Path, quint: str = "quint") -> dict:
    # quint cuts its stdout at the 64 KiB pipe buffer when it exits, so the IR goes through a file.
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "ir.json"
        proc = subprocess.run(
            [quint, "compile", "--target", "json", "--out", str(out), str(spec)], capture_output=True, text=True
        )
        if proc.returncode != 0:
            raise QuintError(f"quint compile failed for {spec}:\n{proc.stderr.strip() or proc.stdout.strip()}")
        return json.loads(out.read_text())


@dataclass
class Module:
    name: str
    doc: str
    decls: list[dict]

    @property
    def defs(self) -> dict[str, dict]:
        return {d["name"]: d for d in self.decls if d.get("kind") == "def"}

    @property
    def vars(self) -> list[str]:
        return [d["name"] for d in self.decls if d.get("kind") == "var"]

    @property
    def typedefs(self) -> dict[str, dict]:
        return {d["name"]: d for d in self.decls if d.get("kind") == "typedef"}


def module_of(ir: dict, name: str) -> Module:
    mods = ir["modules"]
    chosen = next((m for m in mods if m["name"] == name), mods[-1])
    return Module(chosen["name"], chosen.get("doc", ""), chosen["declarations"])


def constructor_types(mod: Module) -> dict[str, str]:
    out = {}
    for name, td in mod.typedefs.items():
        t = td.get("type", {})
        if t.get("kind") == "sum":
            for f in t["fields"]["fields"]:
                out[f["fieldName"]] = name
    return out


def docs(mod: Module) -> dict[str, str]:
    # quint 0.33.1 attaches a sum type's docstring to its last constructor.
    ctor = constructor_types(mod)
    out: dict[str, str] = {}
    for d in mod.decls:
        if d.get("doc"):
            target = ctor.get(d["name"], d["name"]) if d.get("kind") == "def" else d["name"]
            out[target] = (out.get(target, "") + "\n" + d["doc"]).strip()
    return out


def input_factors(mod: Module, typename: str = "Input") -> dict[str, str | None]:
    ctor = constructor_types(mod)
    rec = mod.typedefs[typename]["type"]
    out: dict[str, str | None] = {}
    for f in rec["fields"]["fields"]:
        ft = f["fieldType"]
        if ft.get("kind") == "sum" and ft["fields"]["fields"]:
            out[f["fieldName"]] = ctor.get(ft["fields"]["fields"][0]["fieldName"])
        else:
            out[f["fieldName"]] = ft.get("name")
    return out


def _walk(node) -> Iterator[dict]:
    if isinstance(node, dict):
        yield node
        for v in node.values():
            yield from _walk(v)
    elif isinstance(node, list):
        for v in node:
            yield from _walk(v)


def refs(mod: Module, node, memo: dict | None = None, _stack: set | None = None) -> frozenset[str]:
    memo = {} if memo is None else memo
    stack = set() if _stack is None else _stack
    defs, variables = mod.defs, set(mod.vars)
    out: set[str] = set()
    for n in _walk(node):
        kind = n.get("kind")
        if kind == "app" and n.get("opcode") == "field":
            out.add("in." + n["args"][1]["value"])
            continue
        callee = n.get("opcode") if kind == "app" else n.get("name") if kind == "name" else None
        if kind == "name" and callee in variables:
            out.add("st." + callee)
        elif callee in defs and callee not in stack:
            if callee not in memo:
                stack.add(callee)
                memo[callee] = refs(mod, defs[callee], memo, stack)
                stack.discard(callee)
            out |= memo[callee]
    return frozenset(out)


def match_branches(decl: dict) -> list[tuple[str, dict]]:
    for n in _walk(decl):
        if n.get("kind") == "app" and n.get("opcode") == "matchVariant":
            args = n["args"]
            return [(args[k]["value"], args[k + 1]) for k in range(1, len(args), 2)]
    return []
