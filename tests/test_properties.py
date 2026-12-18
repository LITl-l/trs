"""Properties of trs's pure parts, over generated inputs (ADR 0012). Profiles: tests/conftest.py."""

import random

import jsonschema
from hypothesis import assume, given
from hypothesis import strategies as st

from strategies import ANY_JSON, TYPES, VALUES, json_of, typed_json
from trs.conform import shrink
from trs.jsondata import Json
from trs.protocol import Map, Prim, Record, Seq, Sum, Tuple, Type, json_schema, normalize, shape_error, unknown_tags
from trs.quint.values import QMap, QSet, Value, canonical, parse, render, to_json


# ---------- the shape of observations (ADR 0011) ----------

@given(typed_json())
def test_json_of_the_type_has_its_shape(tj: tuple[Type, Json]):
    t, j = tj
    assert shape_error(t, j) is None
    assert unknown_tags(t, j) == []


def _reorder(t: Type, j: Json, rnd: random.Random) -> Json:
    """`j` with every set and map, at any depth, in another order."""
    match t:
        case Record(fields) if isinstance(j, dict):
            return {n: _reorder(f, j[n], rnd) for n, f in fields}
        case Tuple(items) if isinstance(j, list):
            return [_reorder(f, x, rnd) for f, x in zip(items, j)]
        case Seq(kind, elem) if isinstance(j, list):
            xs = [_reorder(elem, x, rnd) for x in j]
            if kind == "set":
                rnd.shuffle(xs)
            return xs
        case Map(key, value) if isinstance(j, list):
            pairs: list[Json] = [[_reorder(key, kv[0], rnd), _reorder(value, kv[1], rnd)]
                                 for kv in j if isinstance(kv, list)]
            rnd.shuffle(pairs)
            return pairs
        case Sum() if isinstance(j, dict):
            payload = t.payload(str(j["tag"]))
            return j if payload is None else {"tag": j["tag"], "value": _reorder(payload, j["value"], rnd)}
        case _:
            return j


@given(typed_json(), st.randoms())
def test_normalize_ignores_set_and_map_order(tj: tuple[Type, Json], rnd: random.Random):
    t, j = tj
    once = canonical(normalize(t, j))
    assert canonical(normalize(t, _reorder(t, j, rnd))) == once
    assert canonical(normalize(t, normalize(t, j))) == once


@st.composite
def broken(draw: st.DrawFn) -> tuple[Type, Json, str]:
    """A type, JSON of that type with one place broken, and the path of that place."""
    t, j = draw(typed_json())
    places = list(_places(t, j, "observation"))
    t2, j2, path = draw(st.sampled_from(places))
    bad = draw(_wrong(t2, j2))
    return t, _replace(j, path, bad), path


def _places(t: Type, j: Json, path: str):
    yield t, j, path
    match t:
        case Record(fields) if isinstance(j, dict):
            for n, f in fields:
                yield from _places(f, j[n], f"{path}.{n}")
        case Tuple(items) if isinstance(j, list):
            for k, (f, x) in enumerate(zip(items, j)):
                yield from _places(f, x, f"{path}[{k}]")
        case Seq(_, elem) if isinstance(j, list):
            for k, x in enumerate(j):
                yield from _places(elem, x, f"{path}[{k}]")
        case Sum() if isinstance(j, dict):
            payload = t.payload(str(j["tag"]))
            if payload is not None:
                yield from _places(payload, j["value"], f"{path}.value")


def _wrong(t: Type, j: Json) -> st.SearchStrategy[Json]:
    """JSON that `t` never accepts in place of `j`."""
    match t:
        case Prim("bool"):
            return st.sampled_from([0, 1, "true", None, []])
        case Prim("int"):
            return st.sampled_from([True, "1", 1.5, None, []])
        case Prim(_):
            return st.sampled_from([1, True, None, []])
        case Record(fields) if isinstance(j, dict):
            options: list[Json] = [{**j, "zz_extra": 1}, [], "x"]
            options += [{k: v for k, v in j.items() if k != n} for n, _ in fields]
            return st.sampled_from(options)
        case Tuple(items) if isinstance(j, list):
            return st.sampled_from([[*j, 1], {}, "x"] + ([j[:-1]] if items else []))
        case Seq() | Map():
            return st.sampled_from([{}, "x", 1])
        case Sum(ctors):
            choices: list[Json] = [1, None, [], {"tag": 1, "value": 1}]
            choices += [n for n, p in ctors if p is not None]                       # payload missing
            choices += [{"tag": n, "value": 1} for n, p in ctors if p is None]      # payload where none is
            return st.sampled_from(choices)
        case _:
            return st.just(None)


def _replace(j: Json, path: str, new: Json) -> Json:
    if path == "observation":
        return new
    return _set(j, _steps(path.removeprefix("observation")), new)


def _steps(rest: str) -> list[str | int]:
    out: list[str | int] = []
    while rest:
        if rest.startswith("."):
            name = rest[1:].split(".")[0].split("[")[0]
            out.append(name)
            rest = rest[1 + len(name):]
        else:
            end = rest.index("]")
            out.append(int(rest[1:end]))
            rest = rest[end + 1:]
    return out


def _set(j: Json, steps: list[str | int], new: Json) -> Json:
    if not steps:
        return new
    head, rest = steps[0], steps[1:]
    if isinstance(head, int) and isinstance(j, list):
        return [*j[:head], _set(j[head], rest, new), *j[head + 1:]]
    if isinstance(head, str) and isinstance(j, dict):
        return {**j, head: _set(j[head], rest, new)}
    raise AssertionError(f"no {head!r} in {j!r}")


@given(broken())
def test_one_broken_place_is_found_where_it_is(case: tuple[Type, Json, str]):
    t, j, path = case
    error = shape_error(t, j)
    assert error is not None
    assert error.startswith(path), (error, path)


@given(TYPES, ANY_JSON)
def test_schema_and_shape_check_agree(t: Type, j: Json):
    """Two implementations of one shape: trs's check (0011 step 2) and the JSON Schema it prints (step 3)."""
    _agree(t, j)


@given(typed_json())
def test_schema_accepts_json_of_the_type(tj: tuple[Type, Json]):
    _agree(*tj)


def _agree(t: Type, j: Json) -> None:
    error = shape_error(t, j)
    valid = jsonschema.Draft202012Validator(json_schema(t)).is_valid(j)
    if error is None:
        # Tags the spec lacks pass trs's check (they are mismatches) but not the schema.
        assert valid or unknown_tags(t, j), j
    elif valid:
        # JSON Schema compares set elements and map keys as raw JSON: [[1, 2], [2, 1]] in Set[Set[int]] and
        # duplicate map keys are beyond it.
        assert "duplicate" in error, (error, j)


def test_duplicates_are_shape_errors():
    s = Seq("set", Prim("int"))
    assert shape_error(s, [0, 0]) == "observation: duplicate element 0 in Set[int]"
    assert shape_error(Seq("set", s), [[1, 2], [2, 1]]) == "observation: duplicate element [2, 1] in Set[Set[int]]"
    assert shape_error(Map(Prim("str"), Prim("int")), [["a", 1], ["a", 2]]) == \
        'observation: duplicate key "a" in str -> int'
    assert shape_error(Seq("list", Prim("int")), [0, 0]) is None


# ---------- Quint values ----------

@given(VALUES)
def test_rendered_values_parse_back(v: Value):
    assert parse(render(v)) == v


def _shuffled(v: Value, rnd: random.Random) -> Value:
    match v:
        case QSet(items):
            xs = [_shuffled(x, rnd) for x in items]
            rnd.shuffle(xs)
            return QSet(xs)
        case QMap(items):
            kvs = [(_shuffled(k, rnd), _shuffled(x, rnd)) for k, x in items]
            rnd.shuffle(kvs)
            return QMap(kvs)
        case list():
            return [_shuffled(x, rnd) for x in v]
        case tuple():
            return tuple(_shuffled(x, rnd) for x in v)
        case dict():
            return {k: _shuffled(x, rnd) for k, x in v.items()}
        case _:
            return v


@given(VALUES, st.randoms())
def test_json_of_a_value_does_not_depend_on_set_order(v: Value, rnd: random.Random):
    assert canonical(to_json(_shuffled(v, rnd))) == canonical(to_json(v))


# ---------- shrinking (conform) ----------

@st.composite
def mismatching(draw: st.DrawFn):
    """Steps, and a deterministic oracle over them: the model rejects some adjacent pairs, and whether a prefix
    mismatches is an arbitrary function of the prefix, so removing a step can move the mismatch earlier."""
    alphabet = st.integers(0, 4)
    rejected = draw(st.sets(st.tuples(alphabet, alphabet), max_size=4))
    salt, every = draw(st.integers()), draw(st.integers(2, 5))

    def first_mismatch(steps: list[int]) -> int | None:
        if any((a, b) in rejected for a, b in zip(steps, steps[1:])):
            return None
        # hash() of a tuple of ints is the same in every run (PYTHONHASHSEED affects only str and bytes).
        return next((i for i in range(len(steps)) if hash((salt, *steps[: i + 1])) % every == 0), None)

    steps = draw(st.lists(alphabet, min_size=1, max_size=12))
    k = first_mismatch(steps)
    assume(k is not None)
    assert k is not None
    return steps[: k + 1], first_mismatch


@given(mismatching())
def test_shrunk_steps_still_mismatch_and_lose_it_without_any_one_step(case):
    steps, first_mismatch = case
    shrunk = shrink(steps, first_mismatch)
    assert shrunk[0] == steps[0]
    assert first_mismatch(shrunk) == len(shrunk) - 1
    it = iter(steps)
    assert all(s in it for s in shrunk)  # a subsequence: shrinking only removes steps
    for i in range(1, len(shrunk)):
        assert first_mismatch(shrunk[:i] + shrunk[i + 1:]) is None
