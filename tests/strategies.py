"""Hypothesis strategies shared by the property tests (ADR 0012)."""

from hypothesis import strategies as st

from trs.jsondata import Json
from trs.protocol import Map, Prim, Record, Seq, Sum, Tuple, Type, normalize
from trs.quint.values import QMap, QSet, Value, Variant, canonical

FIELD = st.text("abcdefgh", min_size=1, max_size=4)
TAG = st.text("ABCDEFGH", min_size=1, max_size=1).flatmap(lambda c: st.text("abcxyz", max_size=3).map(lambda s: c + s))

PRIMS = st.sampled_from([Prim("bool"), Prim("int"), Prim("str")])


def _compound(inner: st.SearchStrategy[Type]) -> st.SearchStrategy[Type]:
    return st.one_of(
        st.lists(st.tuples(FIELD, inner), max_size=3, unique_by=lambda f: f[0]).map(lambda fs: Record(tuple(fs))),
        st.lists(inner, max_size=3).map(lambda xs: Tuple(tuple(xs))),
        st.tuples(st.sampled_from(["list", "set"]), inner).map(lambda a: Seq(*a)),
        st.tuples(inner, inner).map(lambda a: Map(*a)),
        st.lists(st.tuples(TAG, st.one_of(st.none(), inner)), min_size=1, max_size=3,
                 unique_by=lambda c: c[0]).map(lambda cs: Sum(tuple(cs))),
    )


TYPES: st.SearchStrategy[Type] = st.recursive(PRIMS, _compound, max_leaves=8)


def _key(t: Type, j: Json) -> str:
    """What makes two set elements or map keys the same: their JSON once nested sets and maps are ordered."""
    return canonical(normalize(t, j))


def json_of(t: Type) -> st.SearchStrategy[Json]:
    """JSON in the adapter protocol's form of `t`, with sets and maps in any order."""
    match t:
        case Prim("bool"):
            return st.booleans()
        case Prim("int"):
            return st.integers()
        case Prim(_):
            return st.text(max_size=3)
        case Record(fields):
            return st.fixed_dictionaries({n: json_of(f) for n, f in fields})
        case Tuple(items):
            return st.tuples(*(json_of(i) for i in items)).map(list)
        case Seq("set", elem):
            return st.lists(json_of(elem), max_size=3, unique_by=lambda x: _key(elem, x))
        case Seq(_, elem):
            return st.lists(json_of(elem), max_size=3)
        case Map(key, value):
            return st.lists(st.tuples(json_of(key), json_of(value)), max_size=3,
                            unique_by=lambda kv: _key(key, kv[0])).map(lambda kvs: [[k, v] for k, v in kvs])
        case Sum(ctors):
            return st.one_of(*(st.just(n) if p is None else json_of(p).map(lambda x, n=n: {"tag": n, "value": x})
                               for n, p in ctors))


@st.composite
def typed_json(draw: st.DrawFn) -> tuple[Type, Json]:
    t = draw(TYPES)
    return t, draw(json_of(t))


ANY_JSON: st.SearchStrategy[Json] = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=3),
    lambda c: st.lists(c, max_size=3) | st.dictionaries(st.sampled_from(["a", "b", "tag", "value"]), c, max_size=3),
    max_leaves=6,
)

# Quint values as the REPL prints them. Set, Map, true and false are not constructor names: the REPL text
# `Set(1)` is a set.
VALUES: st.SearchStrategy[Value] = st.recursive(
    st.booleans() | st.integers() | st.text(max_size=4) | TAG.map(Variant),
    lambda c: st.one_of(
        st.tuples(TAG, c).map(lambda a: Variant(*a)),
        st.lists(c, max_size=3).map(QSet),
        st.lists(st.tuples(c, c), max_size=3).map(QMap),
        st.lists(c, max_size=3),
        st.lists(c, max_size=3).map(tuple),
        st.dictionaries(FIELD, c, max_size=3),
    ),
    max_leaves=8,
)
