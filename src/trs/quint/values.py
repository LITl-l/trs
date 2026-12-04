"""Quint REPL value text <-> Python values."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass

from trs.jsondata import Json

# Quint has no null, so None is never a Value: Variant uses it to mean "no payload".
type Value = bool | int | str | Variant | QSet | QMap | list[Value] | tuple[Value, ...] | dict[str, Value]


@dataclass(frozen=True)
class Variant:
    tag: str
    value: Value | None = None


@dataclass
class QSet:
    items: list[Value]


@dataclass
class QMap:
    items: list[tuple[Value, Value]]


class ParseError(ValueError):
    pass


_TOKEN = re.compile(
    r'\s*(?:(?P<str>"(?:[^"\\]|\\.)*")|(?P<int>-?\d+)|(?P<ident>[A-Za-z_][A-Za-z0-9_]*)'
    r"|(?P<arrow>->)|(?P<punct>[()\[\]{},:]))"
)


def _tokens(text: str) -> list[tuple[str, str]]:
    text = text.rstrip()
    out: list[tuple[str, str]] = []
    pos = 0
    while pos < len(text):
        m = _TOKEN.match(text, pos)
        if not m or m.end() == pos or m.lastgroup is None:
            raise ParseError(f"unexpected input at {pos}: {text[pos:pos + 20]!r}")
        out.append((m.lastgroup, m.group(m.lastgroup)))
        pos = m.end()
    return out


class _Parser:
    def __init__(self, tokens: list[tuple[str, str]]) -> None:
        self.tokens, self.i = tokens, 0

    def peek(self) -> tuple[str | None, str | None]:
        return self.tokens[self.i] if self.i < len(self.tokens) else (None, None)

    def take(self, expected: str | None = None) -> tuple[str, str]:
        kind, val = self.peek()
        if kind is None or val is None or (expected is not None and val != expected):
            raise ParseError(f"expected {expected or 'a value'}, got {val!r}")
        self.i += 1
        return kind, val

    def items[T](self, close: str, item: Callable[[], T]) -> list[T]:
        out: list[T] = []
        while self.peek()[1] != close:
            out.append(item())
            if self.peek()[1] == ",":
                self.take(",")
            else:
                break
        self.take(close)
        return out

    def value(self) -> Value:
        kind, val = self.take()
        if kind == "str":
            return json.loads(val)
        if kind == "int":
            return int(val)
        if kind == "ident":
            if val in ("true", "false"):
                return val == "true"
            if self.peek()[1] == "(":
                self.take("(")
                if val == "Set":
                    return QSet(self.items(")", self.value))
                if val == "Map":
                    return QMap(self.items(")", self.pair))
                inner = self.value()
                self.take(")")
                return Variant(val, inner)
            return Variant(val)
        if val == "[":
            return self.items("]", self.value)
        if val == "{":
            return dict(self.items("}", self.field))
        if val == "(":
            return tuple(self.items(")", self.value))
        raise ParseError(f"unexpected token {val!r}")

    def pair(self) -> tuple[Value, Value]:
        key = self.value()
        self.take("->")
        return (key, self.value())

    def field(self) -> tuple[str, Value]:
        kind, name = self.take()
        if kind != "ident":
            raise ParseError(f"expected a field name, got {name!r}")
        self.take(":")
        return (name, self.value())


def parse(text: str) -> Value:
    parser = _Parser(_tokens(text))
    value = parser.value()
    if parser.i != len(parser.tokens):
        raise ParseError(f"trailing input after value: {parser.peek()[1]!r}")
    return value


def render(value: Value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, Variant):
        return value.tag if value.value is None else f"{value.tag}({render(value.value)})"
    if isinstance(value, QSet):
        return "Set(" + ", ".join(render(x) for x in value.items) + ")"
    if isinstance(value, QMap):
        return "Map(" + ", ".join(f"{render(k)} -> {render(v)}" for k, v in value.items) + ")"
    if isinstance(value, list):
        return "[" + ", ".join(render(x) for x in value) + "]"
    if isinstance(value, tuple):
        return "(" + ", ".join(render(x) for x in value) + ")"
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{k}: {render(v)}" for k, v in value.items()) + " }"
    raise TypeError(f"cannot render {type(value).__name__}")


def canonical(j: Json) -> str:
    """Stable text of a JSON value: used to order sets and maps and to print findings."""
    return json.dumps(j, sort_keys=True, ensure_ascii=False)


def to_json(value: Value) -> Json:
    """The adapter-facing JSON form of a Quint value (README: adapter protocol)."""
    if isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, Variant):
        return value.tag if value.value is None else {"tag": value.tag, "value": to_json(value.value)}
    if isinstance(value, (list, tuple)):
        return [to_json(x) for x in value]
    if isinstance(value, QSet):
        return sorted((to_json(x) for x in value.items), key=canonical)
    if isinstance(value, QMap):
        return sorted(([to_json(k), to_json(v)] for k, v in value.items), key=canonical)
    if isinstance(value, dict):
        return {k: to_json(v) for k, v in value.items()}
    raise TypeError(f"no JSON form for {type(value).__name__}")
