"""JSON from quint and from the adapter: one type for it, and reads that check the shape they rely on."""

import json

type Json = None | bool | int | float | str | list[Json] | dict[str, Json]
type JsonObject = dict[str, Json]


class ShapeError(ValueError):
    """JSON that lacks the shape trs reads: quint's output changed, or the adapter broke the protocol."""


def at(j: Json, *path: str | int) -> Json:
    for key in path:
        if isinstance(key, str) and isinstance(j, dict) and key in j:
            j = j[key]
        elif isinstance(key, int) and isinstance(j, list) and -len(j) <= key < len(j):
            j = j[key]
        else:
            raise ShapeError(f"no {key!r} in {_brief(j)}")
    return j


def obj(j: Json, *path: str | int) -> JsonObject:
    v = at(j, *path)
    if not isinstance(v, dict):
        raise ShapeError(f"expected an object at {list(path)}, got {_brief(v)}")
    return v


def arr(j: Json, *path: str | int) -> list[Json]:
    v = at(j, *path)
    if not isinstance(v, list):
        raise ShapeError(f"expected an array at {list(path)}, got {_brief(v)}")
    return v


def text(j: Json, *path: str | int) -> str:
    v = at(j, *path)
    if not isinstance(v, str):
        raise ShapeError(f"expected a string at {list(path)}, got {_brief(v)}")
    return v


def opt_text(o: JsonObject, key: str) -> str | None:
    """`o[key]` when it is a string; None when it is absent. Any other value is a shape error."""
    v = o.get(key)
    if v is not None and not isinstance(v, str):
        raise ShapeError(f"expected a string at {key!r}, got {_brief(v)}")
    return v


def _brief(j: Json) -> str:
    s = json.dumps(j, ensure_ascii=False)
    return s if len(s) <= 80 else s[:77] + "..."
