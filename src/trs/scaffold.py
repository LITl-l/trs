"""`trs adapter init`: a typed Python adapter scaffold for one spec (ADR 0011).

The scaffold is generated once and then belongs to its user. Its types are the spec's, written so that `ty check`
finds a value left out of a mapping (`assert_never`), a field of the wrong type, and a tag the spec lacks. What it
leaves open is the implementation: each place is a `NotImplementedError`, and running the scaffold before filling
them in makes `trs conform` stop with the adapter's error naming the first one it reached.
"""

import json
import keyword
import re
import textwrap
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

from trs.adapter import PROTOCOL_VERSION
from trs.conform import has_stateful, has_stateless
from trs.describe import StepKind, step_kinds, unseen_note
from trs.errors import QuintError
from trs.protocol import Map, Prim, Record, Seq, Sum, Tuple, Type, decide_type, input_type, observation_type, type_of
from trs.quint.ir import Module

# Names the scaffold defines or imports: a spec type with one of these names gets a trailing underscore.
_RESERVED = frozenset({
    "Literal", "Never", "TypedDict", "assert_never", "json", "sys", "Unmapped", "Observation", "todo",
    "reset", "case", "step", "observe", "handle", "main", "bool", "int", "str", "list", "tuple", "dict", "object",
})


def _q(s: str) -> str:
    return json.dumps(s)


def _doc(first: str, todo: str) -> list[str]:
    """A docstring: `first` wrapped, then a TODO paragraph."""
    lines = textwrap.wrap(first, 112)
    return [f'    """{lines[0]}', *(f"    {line}" for line in lines[1:]), "", f'    TODO: {todo}"""']


def _snake(name: str) -> str:
    s = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", "_", name).lower()
    return s if s.isidentifier() and not keyword.iskeyword(s) else f"{s}_"


def _camel(name: str) -> str:
    return "".join(p[:1].upper() + p[1:] for p in name.split("_") if p)


def _param(name: str) -> str:
    return f"{name}_" if keyword.iskeyword(name) or name in _RESERVED else name


def _has_sum(t: Type) -> bool:
    match t:
        case Sum():
            return True
        case Prim():
            return False
        case Record(fields):
            return any(_has_sum(f) for _, f in fields)
        case Tuple(items):
            return any(_has_sum(i) for i in items)
        case Seq(_, elem):
            return _has_sum(elem)
        case Map(key, value):
            return _has_sum(key) or _has_sum(value)


def _observed_variant(t: Type) -> bool:
    """Whether `t`, returned by the adapter, needs its own Python type: one that lets a sum inside be Unmapped."""
    if isinstance(t, Sum):
        return any(p is not None and _has_sum(p) for _, p in t.ctors)
    return _has_sum(t)


def _is_enum(s: Sum) -> bool:
    return all(p is None for _, p in s.ctors)


def _typed_dict(name: str, fields: Sequence[tuple[str, str]], doc: str | None = None) -> str:
    """A TypedDict: class syntax, or the functional one when a key is not a Python identifier."""
    if all(k.isidentifier() and not keyword.iskeyword(k) for k, _ in fields):
        lines = [f"class {name}(TypedDict):"]
        if doc:
            lines.append(f'    """{doc}"""')
        lines += [f"    {k}: {v}" for k, v in fields] or ["    pass"]
        return "\n".join(lines)
    body = ", ".join(f"{_q(k)}: {v}" for k, v in fields)
    return f'{name} = TypedDict("{name}", {{{body}}})'


@dataclass
class _Python:
    """The spec's types as Python types, with the definitions they need, in the order they need them."""
    mod: Module
    spec_names: dict[Type, str] = field(default_factory=dict)  # the spec's `type` names
    taken: set[str] = field(default_factory=lambda: set(_RESERVED))
    names: dict[tuple[Type, bool], str] = field(default_factory=dict)  # (type, observed variant) -> its name
    defs: list[str] = field(default_factory=list)
    sums_in: list[Sum] = field(default_factory=list)   # sums the adapter receives: abstract -> concrete
    sums_out: list[Sum] = field(default_factory=list)  # sums the adapter returns: concrete -> abstract
    parsers: dict[Type, str] = field(default_factory=dict)
    parser_defs: list[str] = field(default_factory=list)
    funcs: set[str] = field(default_factory=set)
    ctors: dict[str, list[tuple[str, str, str]]] = field(default_factory=dict)  # (tag, class, payload)

    def __post_init__(self) -> None:
        for name, td in sorted(self.mod.typedefs.items()):
            node = td.node.get("type")
            if not isinstance(node, dict):
                continue
            try:
                t = type_of(node, self.mod)
            except QuintError:
                continue
            if isinstance(t, (Sum, Record)):
                self.spec_names.setdefault(t, name)

    def fresh(self, base: str) -> str:
        name, n = base, 2
        while name in self.taken or keyword.iskeyword(name):
            name, n = f"{base}{n}", n + 1
        self.taken.add(name)
        return name

    def func(self, base: str) -> str:
        name, n = base, 2
        while name in self.funcs or name in _RESERVED:
            name, n = f"{base}_{n}", n + 1
        self.funcs.add(name)
        return name

    def type_name(self, t: Sum | Record, out: bool, hint: str) -> tuple[str, bool]:
        """The name of `t` (its observed variant when `out` and it holds a sum), and whether it is new."""
        variant = out and _observed_variant(t)
        if (t, variant) in self.names:
            return self.names[(t, variant)], False
        base = self.spec_names.get(t, hint)
        base = base + "_" if base in _RESERVED else base
        if variant and (t, False) in self.names:
            base += "Observed"
        name = self.fresh(base)
        self.names[(t, variant)] = name
        return name, True

    def py(self, t: Type, out: bool, hint: str) -> str:
        """`t` as a Python annotation; a sum the adapter returns may also be `Unmapped`."""
        match t:
            case Prim(name):
                return name
            case Seq(_, elem):
                return f"list[{self.py(elem, out, hint)}]"
            case Map(key, value):
                return f"list[tuple[{self.py(key, out, hint + 'Key')}, {self.py(value, out, hint + 'Value')}]]"
            case Tuple(items):
                inner = ", ".join(self.py(i, out, f"{hint}{k}") for k, i in enumerate(items))
                return f"tuple[{inner or '()'}]"
            case Record(fields):
                name, new = self.type_name(t, out, hint)
                if new:
                    typed = [(n, self.py(f, out, name + _camel(n))) for n, f in fields]
                    self.defs.append(_typed_dict(name, typed))
                return name
            case Sum(ctors):
                name, new = self.type_name(t, out, hint)
                if new:
                    self.ctors[name] = []
                    tags = [n for n, p in ctors if p is None]
                    alts = [f"Literal[{', '.join(_q(n) for n in tags)}]"] if tags else []
                    for n, p in ctors:
                        if p is not None:
                            payload = self.py(p, out, name + n)
                            cls = self.fresh(n + "Observed" if name.endswith("Observed") else n)
                            self.defs.append(_typed_dict(cls, [("tag", f"Literal[{_q(n)}]"), ("value", payload)]))
                            self.ctors[name].append((n, cls, payload))
                            alts.append(cls)
                    self.defs.append(f"{name} = {' | '.join(alts)}")
                if t not in (self.sums_out if out else self.sums_in):
                    (self.sums_out if out else self.sums_in).append(t)
                return f"{name} | Unmapped" if out else name

    def parser(self, t: Type, hint: str) -> str:
        """The name of a function that reads `t` from the JSON trs sends, raising ValueError on anything else."""
        if t in self.parsers:
            return self.parsers[t]
        ann = self.py(t, False, hint)
        match t:
            case Prim(name):
                fname = self.func(f"parse_{name}")
            case Sum() | Record():
                fname = self.func(f"parse_{_snake(self.names[(t, False)])}")
            case _:
                fname = self.func(f"parse_{_snake(hint)}")
        self.parsers[t] = fname
        head = [f"def {fname}(j: object) -> {ann}:"]
        match t:
            case Prim("int"):
                body = ["    if isinstance(j, int) and not isinstance(j, bool):", "        return j",
                        f'    raise ValueError(f"expected int, got {{j!r}}")']
            case Prim(name):
                body = [f"    if isinstance(j, {name}):", "        return j",
                        f'    raise ValueError(f"expected {name}, got {{j!r}}")']
            case Sum(ctors):
                body = ["    match j:"]
                for n, p in ctors:
                    if p is None:
                        body += [f"        case {_q(n)}:", f"            return {_q(n)}"]
                    else:
                        inner = self.parser(p, ann + n)
                        body += [f'        case {{"tag": {_q(n)}, "value": value}}:',
                                 f'            return {{"tag": {_q(n)}, "value": {inner}(value)}}']
                body += ["        case _:", f'            raise ValueError(f"expected {ann}, got {{j!r}}")']
            case Record(fields):
                parts = [f'{_q(n)}: {self.parser(f, ann + _camel(n))}(j[{_q(n)}])' for n, f in fields]
                keys = "{" + ", ".join(_q(n) for n, _ in fields) + "}" if fields else "set()"
                body = [f"    if not isinstance(j, dict) or set(j) != {keys}:",
                        f'        raise ValueError(f"expected {ann}, got {{j!r}}")',
                        f"    return {{{', '.join(parts)}}}"]
            case Seq(_, elem):
                inner = self.parser(elem, hint + "Elem")
                body = ["    if not isinstance(j, list):", f'        raise ValueError(f"expected a list, got {{j!r}}")',
                        f"    return [{inner}(e) for e in j]"]
            case Tuple(items):
                names = [f"a{k}" for k in range(len(items))]
                calls = [f"{self.parser(i, f'{hint}{k}')}(a{k})" for k, i in enumerate(items)]
                body = ["    match j:", f"        case [{', '.join(names)}]:",
                        f"            return ({', '.join(calls)}{',' if len(calls) == 1 else ''})",
                        "        case _:", f'            raise ValueError(f"expected {len(items)} items, got {{j!r}}")']
            case Map(key, value):
                pk, pv = self.parser(key, hint + "Key"), self.parser(value, hint + "Value")
                body = ["    if not isinstance(j, list):", f'        raise ValueError(f"expected a list of pairs, got {{j!r}}")',
                        f"    pairs: {ann} = []", "    for e in j:", "        match e:", "            case [k, v]:",
                        f"                pairs.append(({pk}(k), {pv}(v)))", "            case _:",
                        f'                raise ValueError(f"expected a [key, value] pair, got {{e!r}}")', "    return pairs"]
        self.parser_defs.append("\n".join(head + body))
        return fname

    def placeholder(self, t: Type, what: str) -> str:
        """An expression for a value the adapter returns, left to be read from the implementation."""
        if isinstance(t, Sum):
            return f"{_snake(self.names[(t, _observed_variant(t))])}_of(todo({_q(what)}))"
        return f"todo({_q(what)})"

    def readers(self, t: Type) -> list[str]:
        """The concrete -> abstract functions for the sums inside `t`."""
        match t:
            case Sum(ctors):
                own = [f"{_snake(self.names[(t, _observed_variant(t))])}_of"]
                return own + [r for _, p in ctors if p is not None for r in self.readers(p) if r not in own]
            case Prim():
                return []
            case Record(fields):
                found = [r for _, f in fields for r in self.readers(f)]
            case Tuple(items):
                found = [r for i in items for r in self.readers(i)]
            case Seq(_, elem):
                found = self.readers(elem)
            case Map(key, value):
                found = self.readers(key) + self.readers(value)
        return list(dict.fromkeys(found))


def _concrete(py: _Python, s: Sum) -> str:
    name = py.names[(s, False)]
    lines = [f"def concrete_{_snake(name)}(v: {name}) -> object:",
             f'    """The spec\'s {name} -> what it is in the implementation (an argument, a call, a setting).',
             "",
             '    TODO: one case per value, then give the return type its own type."""',
             "    match v:"]
    for n, p in s.ctors:
        lines.append(f"        case {_q(n)}:" if p is None else f'        case {{"tag": {_q(n)}, "value": value}}:')
        lines.append(f'            raise NotImplementedError("{name}.{n}")')
    lines += ["        case _:", "            assert_never(v)"]
    return "\n".join(lines)


def _abstract(py: _Python, s: Sum) -> str:
    name = py.names[(s, _observed_variant(s))]
    spec = py.names[(s, False)] if (s, False) in py.names else name  # the spec's name, for the prose
    f = _snake(name)
    if _is_enum(s):
        values = ", ".join(_q(n) for n, _ in s.ctors)
        lines = [f"{f.upper()}_VALUES: tuple[{name}, ...] = ({values}{',' if len(s.ctors) == 1 else ''})", "", "",
                 f"def means_{f}(v: {name}, state: object) -> bool:",
                 f'    """Whether the implementation\'s `state` is the spec\'s {spec} `v`.',
                 "",
                 '    TODO: one condition per value, and give `state` its own type."""',
                 "    match v:"]
        for n, _ in s.ctors:
            lines += [f"        case {_q(n)}:", f'            raise NotImplementedError("{spec}.{n}")']
        lines += ["        case _:", "            assert_never(v)", "", "",
                  f"def {f}_of(state: object) -> {name} | Unmapped:",
                  f'    """The spec\'s {spec} for the implementation\'s `state`: Unmapped when no value means it."""',
                  f"    found = [v for v in {f.upper()}_VALUES if means_{f}(v, state)]",
                  "    if len(found) > 1:",
                  f'        raise ValueError(f"{{state!r}} means more than one {spec}: {{found}}")',
                  "    return found[0] if found else Unmapped(repr(state))"]
        return "\n".join(lines)
    classes = {n: (cls, payload) for n, cls, payload in py.ctors[name]}
    shapes = [f"    #   {_q(n)}" if n not in classes
              else f"    #   {classes[n][0]}(tag={_q(n)}, value=...)  # value: {classes[n][1]}" for n, _ in s.ctors]
    return "\n".join([
        f"def {f}_of(state: object) -> {name} | Unmapped:",
        f'    """The spec\'s {spec} for the implementation\'s `state`: Unmapped(...) when no value means it.',
        "",
        '    TODO: return one of these, and give `state` its own type."""',
        *shapes,
        f'    raise NotImplementedError("{spec}")'])


def _step_section(py: _Python, kinds: list[StepKind], obs: Record, note: str) -> tuple[list[str], list[str]]:
    """The step functions to fill in, and the dispatch that calls them."""
    funcs: list[str] = []
    by_action: dict[str, int] = {}
    for k in kinds:
        by_action[k.action] = by_action.get(k.action, 0) + 1
    dispatch = ["def step(action: str, args: dict[str, object]) -> Observation:", "    match action:"]
    for k in kinds:
        fname = py.func(f"do_{_snake(k.action)}")
        params = [(n, _param(n), t) for n, t in k.args.fields]
        sig = ", ".join(f"{p}: {py.py(t, False, _camel(k.replayed) + _camel(n))}" for n, p, t in params)
        about = [f"step `{k.action}" + (f"({', '.join(n for n, _, _ in params)})" if params else "") + "`."]
        if not k.seen:
            about.append(note[:1].upper() + note[1:] + ".")
        elif k.action != k.replayed:
            about.append(f"The model replays it with {k.replayed}.")
        funcs.append("\n".join([
            f"def {fname}({sig}) -> None:",
            *_doc(" ".join(about), "do it on the implementation."),
            f'    raise NotImplementedError("step {k.action}")']))
        guard = f" if sorted(args) == {sorted(n for n, _, _ in params)!r}" if by_action[k.action] > 1 else ""
        call_args = ", ".join(f'{py.parser(t, _camel(k.replayed) + _camel(n))}(args["{n}"])' for n, _, t in params)
        dispatch += [f"        case {_q(k.action)}{guard}:", f"            {fname}({call_args})"]
    dispatch += ["        case _:", '            raise ValueError(f"unknown action {action!r} with args {sorted(args)}")',
                 "    return observe()"]
    fields: list[str] = []
    for n, t in obs.fields:
        readers = [] if isinstance(t, Sum) else py.readers(t)
        hint = f"  # with {', '.join(readers)}" if readers else ""
        fields.append(f'        {_q(n)}: {py.placeholder(t, f"read {n} from the implementation")},{hint}')
    funcs.append("\n".join([
        "def observe() -> Observation:",
        '    """After each step: the state variables tagged @observe, read from the implementation.',
        "",
        '    TODO: read each one."""',
        "    return {", *fields, "    }"]))
    return funcs, dispatch


def scaffold(spec: Path, mod: Module, traces: int = 20, max_steps: int = 10, seed: int = 0,
             quint: str = "quint") -> str:
    """The text of a typed Python adapter for `mod`, with the step actions the generated traces send."""
    if not (has_stateless(mod) or has_stateful(mod)):
        raise QuintError("nothing to scaffold: define decide and ALL_INPUTS, or tag state variables with @observe")
    kinds = step_kinds(spec, mod, traces, max_steps, seed, quint) if has_stateful(mod) else []
    return render(spec.name, mod, kinds, unseen_note(traces, max_steps, seed))


def render(spec_name: str, mod: Module, kinds: list[StepKind], note: str) -> str:
    """The scaffold's text for these kinds of step request (`note` explains the ones no trace had)."""
    stateless, stateful = has_stateless(mod), has_stateful(mod)
    py = _Python(mod)
    # The adapter receives these: their types come first, so the names without a suffix are theirs.
    in_t = input_type(mod) if stateless else None
    in_ann = py.py(in_t, False, "Input") if in_t is not None else ""
    in_parse = py.parser(in_t, "Input") if in_t is not None else ""
    for k in kinds:
        for n, t in k.args.fields:
            py.py(t, False, _camel(k.replayed) + _camel(n))
    obs = observation_type(mod) if stateful else None
    if obs is not None:
        typed = [(n, py.py(t, True, _camel(n))) for n, t in obs.fields]
        py.defs.append(_typed_dict("Observation", typed, "What a step reply carries: the variables tagged @observe."))
    out_t = decide_type(mod) if stateless else None
    out_ann = py.py(out_t, True, "Decision") if out_t is not None else ""

    sections: list[str] = []
    impl: list[str] = ["\n".join([
        "def reset() -> None:",
        '    """Put the implementation back in its initial state: trs sends this before each trace.',
        "",
        '    TODO: reset the implementation."""',
        '    raise NotImplementedError("reset")'])]
    dispatch: list[str] = []
    if obs is not None:
        funcs, dispatch = _step_section(py, kinds, obs, note)
        impl += funcs
    if out_t is not None:
        impl.append("\n".join([
            f"def case(i: {in_ann}) -> {out_ann}:",
            '    """What the implementation decides for the input `i` (the spec\'s decide). No reset comes before',
            "    a case: set up what the input describes, then run it.",
            "",
            '    TODO: set up and run `i` on the implementation."""',
            f"    return {py.placeholder(out_t, 'run i on the implementation')}"]))

    handlers = ['            case "reset":', "                reset()", "                return {}"]
    if obs is not None:
        handlers += ['            case "step":', '                action, args = msg["action"], msg["args"]',
                     "                if not isinstance(action, str) or not isinstance(args, dict):",
                     '                    raise ValueError(f"not an action name and its args: {action!r}, {args!r}")',
                     '                return {"observation": step(action, args)}']
    if out_t is not None:
        handlers += ['            case "case":', f'                return {{"observation": case({in_parse}(msg["input"]))}}']
    handlers += ["            case kind:", '                return {"error": f"unknown message type {kind!r}"}']

    sections.append(f'''"""trs adapter for {spec_name} (module {mod.name}).

Generated by `trs adapter init` for adapter protocol {PROTOCOL_VERSION}. It is generated once: the file is yours now.
When the spec changes, `trs conform` stops at the first observation that no longer has the spec's shape (exit 2).

Fill in, from the top:
1. abstract -> concrete and concrete -> abstract: how each of the spec's values maps to the implementation.
   This is the part to review.
2. the implementation: reset, each step's action, observe, and case.
Then check the types with `ty check` on this file: a value left out of a mapping is an error there.
Needs Python 3.11 or later.
"""

import json
import sys
from typing import Literal, Never, TypedDict, assert_never


class Unmapped(str):
    """A state of the implementation the spec has no value for. Sent as is: trs reports it as a mismatch."""


def todo(what: str) -> Never:
    raise NotImplementedError(what)''')
    sections.append("# ---------- the spec's types (as `trs adapter describe` prints them) ----------")
    sections += py.defs
    if py.sums_in:
        sections.append("# ---------- abstract -> concrete: review this part ----------")
        sections += [_concrete(py, s) for s in py.sums_in]
    if py.sums_out:
        sections.append("# ---------- concrete -> abstract: review this part ----------")
        sections += [_abstract(py, s) for s in py.sums_out]
    sections.append("# ---------- the implementation: TODO ----------")
    sections += impl
    sections.append("# ---------- the protocol: no need to edit below ----------")
    sections += py.parser_defs
    if dispatch:
        sections.append("\n".join(dispatch))
    sections.append("\n".join([
        "def handle(msg: dict[str, object]) -> dict[str, object]:",
        "    try:",
        '        match msg["type"]:',
        *handlers,
        "    except Exception as e:  # noqa: BLE001 - reported to trs as the adapter's error",
        '        return {"error": f"{type(e).__name__}: {e}"}']))
    sections.append("\n".join([
        "def main() -> None:",
        "    for line in sys.stdin:",
        "        msg = json.loads(line)",
        "        reply = handle(msg) if isinstance(msg, dict) else {\"error\": f\"not an object: {msg!r}\"}",
        "        print(json.dumps(reply), flush=True)",
        "",
        "",
        'if __name__ == "__main__":',
        "    main()"]))
    text = sections[0]
    for prev, s in zip(sections, sections[1:]):
        alias = "\n" not in prev + s and not prev.startswith("#") and not s.startswith("#")  # consecutive one-line aliases
        text += ("\n" if alias else "\n\n" if prev.startswith("# ----------") else "\n\n\n") + s
    return text + "\n"
