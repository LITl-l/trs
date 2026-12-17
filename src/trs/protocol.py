"""The shape of what the adapter returns, derived from the spec's types (ADR 0011).

The check looks at JSON shape only (types, fields, lengths). Whether the values are the spec's is the
comparison's job. A variant tag the type does not know is a shape the adapter may send: it is how an
implementation in a state the model lacks shows up, and the comparison reports it as a mismatch.
"""

import json
from dataclasses import dataclass

from trs.errors import QuintError
from trs.jsondata import Json, JsonObject, arr, at, obj, opt_text, text
from trs.model import actions, observed_vars
from trs.quint.ir import Module
from trs.quint.values import canonical


@dataclass(frozen=True)
class Prim:
    name: str  # bool | int | str


@dataclass(frozen=True)
class Record:
    fields: tuple[tuple[str, "Type"], ...]


@dataclass(frozen=True)
class Tuple:
    items: tuple["Type", ...]


@dataclass(frozen=True)
class Seq:
    kind: str  # list | set
    elem: "Type"


@dataclass(frozen=True)
class Map:
    key: "Type"
    value: "Type"


@dataclass(frozen=True)
class Sum:
    ctors: tuple[tuple[str, "Type | None"], ...]  # payload None: a tag without payload

    def payload(self, tag: str) -> "Type | None":
        return dict(self.ctors)[tag]

    def knows(self, tag: str) -> bool:
        return tag in dict(self.ctors)


type Type = Prim | Record | Tuple | Seq | Map | Sum


def _row(t: JsonObject) -> list[tuple[str, JsonObject]]:
    row = obj(t, "fields")
    if row.get("kind") == "empty":
        return []
    return [(text(f, "fieldName"), obj(f, "fieldType")) for f in arr(row, "fields")]


def _is_unit(t: JsonObject) -> bool:
    return t.get("kind") == "tup" and not _row(t)


def _declared_order(row: list[tuple[str, JsonObject]], mod: Module) -> list[tuple[str, JsonObject]]:
    """The constructors in the order of the `type` that declares them: inference may reorder them."""
    names = {n for n, _ in row}
    for td in mod.typedefs.values():
        declared = td.node.get("type")
        if isinstance(declared, dict) and declared.get("kind") == "sum" and {n for n, _ in _row(declared)} == names:
            fields = dict(row)
            return [(n, fields[n]) for n, _ in _row(declared)]
    return row


def type_of(t: JsonObject, mod: Module, _seen: frozenset[str] = frozenset()) -> Type:
    """A protocol type from an IR type (as in `quint compile --target json`)."""
    kind = text(t, "kind")
    if kind in ("bool", "int", "str"):
        return Prim(kind)
    if kind == "rec":
        return Record(tuple((n, type_of(f, mod, _seen)) for n, f in _row(t)))
    if kind == "tup":
        return Tuple(tuple(type_of(f, mod, _seen) for _, f in _row(t)))
    if kind in ("list", "set"):
        return Seq(kind, type_of(obj(t, "elem"), mod, _seen))
    if kind == "fun":
        return Map(type_of(obj(t, "arg"), mod, _seen), type_of(obj(t, "res"), mod, _seen))
    if kind == "sum":
        row = _declared_order(_row(t), mod)
        return Sum(tuple((n, None if _is_unit(f) else type_of(f, mod, _seen)) for n, f in row))
    if kind == "const":  # an alias the IR left unexpanded
        name = text(t, "name")
        td = mod.typedefs.get(name)
        if td is None or name in _seen or not isinstance(td.node.get("type"), dict):
            raise QuintError(f"cannot resolve type {name!r}")
        return type_of(obj(td.node, "type"), mod, _seen | {name})
    raise QuintError(f"type {kind!r} has no JSON form in the adapter protocol")


def observation_type(mod: Module) -> Record:
    """`step` replies: the state variables tagged @observe."""
    names = set(observed_vars(mod))
    return Record(tuple((d.name, type_of(mod.type_of(d), mod)) for d in sorted(mod.decls, key=lambda d: d.name)
                        if d.kind == "var" and d.name in names))


def decide_type(mod: Module) -> Type:
    """`case` replies: what `decide` returns."""
    return type_of(obj(mod.type_of(mod.defs["decide"]), "res"), mod)


def input_type(mod: Module) -> Type:
    """`case` requests: an element of ALL_INPUTS."""
    t = mod.type_of(mod.defs["ALL_INPUTS"])
    if t.get("kind") != "set":
        raise QuintError(f"ALL_INPUTS is not a set: its type is {t.get('kind')!r}")
    return type_of(obj(t, "elem"), mod)


def args_type(mod: Module, action: str) -> Record:
    """`step` request args for a step the model replays with `action`: its parameters, in declared order."""
    params = actions(mod)[action]
    if not params:
        return Record(())
    t = mod.type_of(mod.defs[action])
    types = arr(t, "args") if t.get("kind") == "oper" else []
    if len(types) != len(params):
        raise QuintError(f"cannot read the parameter types of {action!r}")
    return Record(tuple((p, type_of(obj(a), mod)) for p, a in zip(params, types)))


def show(t: Type) -> str:
    match t:
        case Prim(name):
            return name
        case Record(fields):
            return "{ " + ", ".join(f"{n}: {show(f)}" for n, f in fields) + " }"
        case Tuple(items):
            return "(" + ", ".join(show(i) for i in items) + ")"
        case Seq(kind, elem):
            return f"{kind.capitalize()}[{show(elem)}]"
        case Map(key, value):
            return f"{show(key)} -> {show(value)}"
        case Sum(ctors):
            return " | ".join(n if p is None else f"{n}({show(p)})" for n, p in ctors)


def _brief(j: Json) -> str:
    s = json.dumps(j, ensure_ascii=False)
    return s if len(s) <= 80 else s[:77] + "..."


def _duplicate(elem: Type, items: list[Json], path: str, what: str, t: Type) -> str | None:
    """A set element or map key given twice: the model's value cannot hold it twice, so the JSON is malformed."""
    seen: set[str] = set()
    for x in items:
        key = canonical(normalize(elem, x))  # nested sets and maps in any order are the same value
        if key in seen:
            return f"{path}: duplicate {what} {_brief(x)} in {show(t)}"
        seen.add(key)
    return None


def shape_error(t: Type, j: Json, path: str = "observation") -> str | None:
    """The first place where `j` does not have the JSON shape of `t`, or None."""
    def wrong() -> str:
        return f"{path}: expected {show(t)}, got {_brief(j)}"

    match t:
        case Prim("bool"):
            return None if isinstance(j, bool) else wrong()
        case Prim("int"):
            return None if isinstance(j, int) and not isinstance(j, bool) else wrong()
        case Prim(_):
            return None if isinstance(j, str) else wrong()
        case Record(fields):
            if not isinstance(j, dict):
                return wrong()
            names = [n for n, _ in fields]
            missing = [n for n in names if n not in j]
            extra = sorted(k for k in j if k not in names)
            if missing or extra:
                parts = ([f"missing {', '.join(missing)}"] if missing else []) + \
                        ([f"unexpected {', '.join(extra)}"] if extra else [])
                return f"{path}: {'; '.join(parts)} (expected {show(t)})"
            return next((e for n, f in fields if (e := shape_error(f, j[n], f"{path}.{n}"))), None)
        case Tuple(items):
            if not (isinstance(j, list) and len(j) == len(items)):
                return wrong()
            return next((e for k, (f, x) in enumerate(zip(items, j)) if (e := shape_error(f, x, f"{path}[{k}]"))),
                        None)
        case Seq(kind, elem):
            if not isinstance(j, list):
                return wrong()
            e = next((e for k, x in enumerate(j) if (e := shape_error(elem, x, f"{path}[{k}]"))), None)
            return e or (_duplicate(elem, j, path, "element", t) if kind == "set" else None)
        case Map(key, value):
            if not isinstance(j, list):
                return wrong()
            for k, kv in enumerate(j):
                if not (isinstance(kv, list) and len(kv) == 2):
                    return f"{path}[{k}]: expected a [key, value] pair, got {_brief(kv)}"
                e = shape_error(key, kv[0], f"{path}[{k}][0]") or shape_error(value, kv[1], f"{path}[{k}][1]")
                if e:
                    return e
            return _duplicate(key, [at(kv, 0) for kv in j], path, "key", t)
        case Sum():
            if isinstance(j, str):
                if t.knows(j) and t.payload(j) is not None:
                    return f"{path}: {j} carries a value: expected {{\"tag\": \"{j}\", \"value\": ...}}, got {_brief(j)}"
                return None
            if not (isinstance(j, dict) and set(j) == {"tag", "value"} and isinstance(j["tag"], str)):
                return wrong()
            tag = j["tag"]
            if not t.knows(tag):
                return None
            payload = t.payload(tag)
            if payload is None:
                return f"{path}: {tag} carries no value: expected \"{tag}\", got {_brief(j)}"
            return shape_error(payload, j["value"], f"{path}.value")


def normalize(t: Type, j: Json) -> Json:
    """`j` with sets and maps in the order `to_json` gives the model's values. `j` must have `t`'s shape."""
    match t:
        case Record(fields) if isinstance(j, dict):
            return {n: normalize(f, j[n]) for n, f in fields}
        case Tuple(items) if isinstance(j, list):
            return [normalize(f, x) for f, x in zip(items, j)]
        case Seq("set", elem) if isinstance(j, list):
            return sorted((normalize(elem, x) for x in j), key=canonical)
        case Seq(_, elem) if isinstance(j, list):
            return [normalize(elem, x) for x in j]
        case Map(key, value) if isinstance(j, list):
            pairs: list[Json] = [[normalize(key, at(kv, 0)), normalize(value, at(kv, 1))] for kv in j]
            return sorted(pairs, key=canonical)
        case Sum() if isinstance(j, dict) and t.knows(text(j, "tag")):
            payload = t.payload(text(j, "tag"))
            return j if payload is None else {"tag": j["tag"], "value": normalize(payload, j["value"])}
        case _:
            return j


def unknown_tags(t: Type, j: Json, path: str = "observation") -> list[str]:
    """Variant tags in `j` that `t` does not have: states the model lacks. `j` must have `t`'s shape."""
    match t:
        case Record(fields) if isinstance(j, dict):
            return [u for n, f in fields for u in unknown_tags(f, j[n], f"{path}.{n}")]
        case Tuple(items) if isinstance(j, list):
            return [u for k, (f, x) in enumerate(zip(items, j)) for u in unknown_tags(f, x, f"{path}[{k}]")]
        case Seq(_, elem) if isinstance(j, list):
            return [u for k, x in enumerate(j) for u in unknown_tags(elem, x, f"{path}[{k}]")]
        case Map(key, value) if isinstance(j, list):
            return [u for k, kv in enumerate(j)
                    for u in unknown_tags(key, at(kv, 0), f"{path}[{k}][0]")
                    + unknown_tags(value, at(kv, 1), f"{path}[{k}][1]")]
        case Sum():
            tag = j if isinstance(j, str) else opt_text(obj(j), "tag")
            if tag is None or not t.knows(tag):
                return [f"{path} = {_brief(j)} is not one of {show(t)}"]
            payload = t.payload(tag)
            return [] if payload is None or isinstance(j, str) else unknown_tags(payload, obj(j)["value"], f"{path}.value")
        case _:
            return []


def json_schema(t: Type) -> JsonObject:
    """`t` as JSON Schema (2020-12), for `trs adapter describe`. Tags are the spec's: a tag it lacks in an
    observation is still sent on and compared (a mismatch), but no longer matches this schema."""
    match t:
        case Prim(name):
            return {"type": {"bool": "boolean", "int": "integer", "str": "string"}[name]}
        case Record(fields):
            return {"type": "object", "properties": {n: json_schema(f) for n, f in fields},
                    "required": [n for n, _ in fields], "additionalProperties": False}
        case Tuple(items):
            return {"type": "array", "prefixItems": [json_schema(i) for i in items], "items": False,
                    "minItems": len(items), "maxItems": len(items)}
        case Seq(kind, elem):
            return {"type": "array", "items": json_schema(elem)} | ({"uniqueItems": True} if kind == "set" else {})
        case Map(key, value):
            return {"type": "array", "items": json_schema(Tuple((key, value)))}
        case Sum(ctors):
            tags: list[Json] = [n for n, p in ctors if p is None]
            alts: list[JsonObject] = [{"enum": tags}] if tags else []
            for n, p in ctors:
                if p is not None:
                    alts.append({"type": "object", "properties": {"tag": {"const": n}, "value": json_schema(p)},
                                 "required": ["tag", "value"], "additionalProperties": False})
            return alts[0] if len(alts) == 1 else {"oneOf": list[Json](alts)}
