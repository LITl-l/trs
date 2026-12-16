"""Observation shapes from the spec's types (ADR 0011)."""

import pytest

from trs.protocol import (Map, Prim, Record, Seq, Sum, Tuple, decide_type, normalize, observation_type, shape_error,
                          show, type_of, unknown_tags)
from trs.jsondata import Json
from trs.quint.ir import load_ir, module_of

BOOL, INT, STR = Prim("bool"), Prim("int"), Prim("str")
UI = Sum((("Editing", None), ("Saving", None)))
SHAPE = Sum((("Circle", INT), ("Square", None)))
OBS = Record((("draft", Sum((("Empty", None), ("Edited", None)))), ("saved", BOOL), ("ui", UI)))


def test_show_reads_like_quint():
    assert show(OBS) == "{ draft: Empty | Edited, saved: bool, ui: Editing | Saving }"
    assert show(SHAPE) == "Circle(int) | Square"
    assert show(Map(INT, Seq("set", STR))) == "int -> Set[str]"
    assert show(Tuple((INT, STR))) == "(int, str)"


@pytest.mark.parametrize("t, j", [
    (BOOL, True), (INT, 3), (STR, "x"),
    (OBS, {"draft": "Empty", "saved": False, "ui": "Saving"}),
    (UI, "Loading"),                                   # unknown tag: a mismatch, not a shape error
    (SHAPE, {"tag": "Circle", "value": 2}), (SHAPE, "Square"),
    (SHAPE, {"tag": "Hexagon", "value": [1, 2]}),     # unknown tag with any payload
    (Tuple((INT, STR)), [1, "a"]),
    (Seq("set", INT), [3, 1]), (Map(INT, BOOL), [[1, True]]),
])
def test_shapes_that_pass(t, j):
    assert shape_error(t, j) is None


@pytest.mark.parametrize("t, j, error", [
    (BOOL, 0, "observation: expected bool, got 0"),
    (INT, True, "observation: expected int, got true"),
    (INT, 1.0, "observation: expected int, got 1.0"),
    (STR, 1, "observation: expected str, got 1"),
    (OBS, {"saved": False, "ui": "Saving"}, "observation: missing draft (expected {"),
    (OBS, {"draft": "Empty", "saved": False, "ui": "Saving", "x": 1}, "observation: unexpected x (expected {"),
    (OBS, {"draft": "Empty", "saved": 0, "ui": "Saving"}, "observation.saved: expected bool, got 0"),
    (UI, 1, "observation: expected Editing | Saving, got 1"),
    (SHAPE, "Circle", 'observation: Circle carries a value: expected {"tag": "Circle", "value": ...}'),
    (SHAPE, {"tag": "Square", "value": 1}, 'observation: Square carries no value: expected "Square"'),
    (SHAPE, {"tag": "Circle", "value": "r"}, "observation.value: expected int"),
    (SHAPE, {"tag": "Circle"}, "observation: expected Circle(int) | Square"),
    (Tuple((INT, STR)), [1], "observation: expected (int, str)"),
    (Seq("list", INT), [1, "2"], "observation[1]: expected int"),
    (Map(INT, BOOL), [[1]], "observation[0]: expected a [key, value] pair"),
    (Map(INT, BOOL), [[1, 2]], "observation[0][1]: expected bool"),
])
def test_shapes_that_fail(t, j, error):
    found = shape_error(t, j)
    assert found is not None and found.startswith(error), found


def test_sets_and_maps_are_ordered_as_the_model_writes_them():
    t = Record((("m", Map(STR, INT)), ("s", Seq("set", SHAPE)), ("xs", Seq("list", INT))))
    j: Json = {"m": [["b", 1], ["a", 2]], "s": ["Square", {"tag": "Circle", "value": 1}], "xs": [2, 1]}
    assert normalize(t, j) == {"m": [["a", 2], ["b", 1]], "s": ["Square", {"tag": "Circle", "value": 1}],
                               "xs": [2, 1]}  # lists keep their order


def test_unknown_tags_are_named_with_their_path():
    t = Record((("ui", UI), ("shapes", Seq("list", SHAPE))))
    j: Json = {"ui": "Loading", "shapes": ["Square", {"tag": "Star", "value": 5}]}
    assert unknown_tags(t, j) == [
        'observation.ui = "Loading" is not one of Editing | Saving',
        'observation.shapes[1] = {"tag": "Star", "value": 5} is not one of Circle(int) | Square',
    ]
    assert unknown_tags(t, {"ui": "Saving", "shapes": []}) == []


@pytest.mark.quint
def test_types_come_from_the_ir(settings_spec, tmp_path):
    mod = module_of(load_ir(settings_spec), "Settings")
    assert show(observation_type(mod)) == \
        "{ draft: Empty | Edited, saved: bool, ui: Editing | Saving | ErrorShown | Done | Denied }"
    assert show(decide_type(mod)) == "Saved | KeptWithError | Rejected"

    spec = tmp_path / "T.qnt"
    spec.write_text("""module T {
  type Shape = Circle(int) | Square
  var a: Set[int]
  var m: int -> List[str]
  var p: (Shape, { x: int })
  action init = all { a' = Set(1), m' = Map(1 -> ["x"]), p' = (Square, { x: 1 }) }
  action step = init
}
""", encoding="utf-8")
    t = module_of(load_ir(spec), "T")
    types = {d.name: show(type_of(t.type_of(d), t)) for d in t.decls if d.kind == "var"}
    assert types == {"a": "Set[int]", "m": "int -> List[str]", "p": "(Circle(int) | Square, { x: int })"}
