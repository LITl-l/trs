import json

import pytest

from trs.jsondata import Json
from trs.quint.itf import Step, decode, encode, load_steps, steps_of, write_trace
from trs.quint.values import QMap, QSet, Value, Variant

UNIT: Json = {"#tup": []}
NONE = {"tag": "None", "value": UNIT}


def some(v):
    return {"tag": "Some", "value": v}


TRACE: Json = {
    "vars": ["ui", "mbt::actionTaken", "mbt::nondetPicks"],
    "states": [
        {"ui": {"tag": "Editing", "value": UNIT}, "mbt::actionTaken": "init",
         "mbt::nondetPicks": {"n": NONE, "o": some({"tag": "Change", "value": UNIT}),
                              "r": some({"tag": "Admin", "value": UNIT})}},
        {"ui": {"tag": "Editing", "value": UNIT}, "mbt::actionTaken": "edit",
         "mbt::nondetPicks": {"n": NONE, "o": NONE, "r": NONE}},
    ],
}


def test_steps_keep_only_the_picks_that_were_made():
    assert steps_of(TRACE) == [
        Step("init", {"o": Variant("Change"), "r": Variant("Admin")}),
        Step("edit", {}),
    ]


def test_state_without_mbt_metadata_is_rejected():
    with pytest.raises(ValueError, match="mbt::actionTaken"):
        steps_of({"states": [{"ui": {"tag": "Editing", "value": UNIT}}]})


def test_decode_understands_itf_encodings():
    assert decode({"#bigint": "-3"}) == -3
    assert decode({"#tup": [1, True]}) == (1, True)
    assert decode({"#set": [{"tag": "A", "value": UNIT}]}) == QSet([Variant("A")])
    assert decode({"#map": [["k", {"#bigint": "1"}]]}) == QMap([("k", 1)])
    assert decode({"tag": "Total", "value": {"#bigint": "6"}}) == Variant("Total", 6)
    assert decode({"role": {"tag": "Viewer", "value": UNIT}}) == {"role": Variant("Viewer")}


def test_encode_inverts_decode():
    values: list[Value] = [5, True, "x", Variant("A"), Variant("T", 2), (1, 2), QSet([1]), QMap([(1, 2)]), [1], {"a": Variant("B")}]
    for v in values:
        assert decode(encode(v)) == v


def test_written_trace_loads_back(tmp_path):
    steps = [Step("init", {"r": Variant("Admin"), "o": Variant("Add")}), Step("edit")]
    states: list[dict[str, Value]] = [{"ui": Variant("Editing")}, {"ui": Variant("Editing")}]
    observed: list[Json] = [{"ui": "Editing"}, {"ui": "Editing"}]
    path = write_trace(tmp_path / "cx.itf.json", steps, states, observed, "Settings.qnt", "test")
    assert load_steps(path) == steps
    doc = json.loads(path.read_text(encoding="utf-8"))
    assert doc["states"][1]["trs::observed"] == {"ui": "Editing"}
    assert "trs::observed" in doc["vars"]
    assert doc["states"][0]["ui"] == {"tag": "Editing", "value": UNIT}
    assert path.read_text(encoding="utf-8").endswith("\n")


def test_malformed_nondet_picks_is_a_value_error():
    bad: Json = {"states": [{"mbt::actionTaken": "init", "mbt::nondetPicks": {"r": "oops"}}]}
    with pytest.raises(ValueError, match="ITF state 0: malformed mbt::nondetPicks"):
        steps_of(bad)
