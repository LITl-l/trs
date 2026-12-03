import pytest

from trs.quint.values import ParseError, QMap, QSet, Variant, canonical, parse, render, to_json


def test_scalars():
    assert parse("3") == 3
    assert parse("-3") == -3
    assert parse("true") is True
    assert parse('"UC-01/AC-基本正常-001"') == "UC-01/AC-基本正常-001"


def test_variants():
    assert parse("Rejected") == Variant("Rejected")
    assert parse("Total(6)") == Variant("Total", 6)


def test_multiline_set_of_records():
    text = "Set(\n  { net: NetFail, op: Add, role: Viewer },\n  { net: NetOk, op: Add, role: Viewer }\n)"
    value = parse(text)
    assert isinstance(value, QSet)
    assert value.items == [
        {"net": Variant("NetFail"), "op": Variant("Add"), "role": Variant("Viewer")},
        {"net": Variant("NetOk"), "op": Variant("Add"), "role": Variant("Viewer")},
    ]


def test_empty_set():
    assert parse("Set()") == QSet([])


def test_mixed_tuple_round_trips():
    text = '(1, "a", [1, 2], Map(1 -> true), Set(1), -3)'
    value = parse(text)
    assert value == (1, "a", [1, 2], QMap([(1, True)]), QSet([1]), -3)
    assert render(value) == text


def test_record_renders_like_quint():
    assert render({"net": Variant("NetOk"), "op": Variant("Add")}) == "{ net: NetOk, op: Add }"


def test_garbage_raises():
    with pytest.raises(ParseError):
        parse("Set(1, ")
    with pytest.raises(ParseError):
        parse("1 2")


def test_to_json_gives_the_adapter_form():
    assert to_json(Variant("Admin")) == "Admin"
    assert to_json(Variant("Total", 6)) == {"tag": "Total", "value": 6}
    assert to_json({"role": Variant("Viewer"), "saved": False}) == {"role": "Viewer", "saved": False}
    assert to_json((1, "a")) == [1, "a"]
    assert to_json(QSet([3, 1, 2])) == [1, 2, 3]
    assert to_json(QMap([(Variant("B"), 1), (Variant("A"), 2)])) == [["A", 2], ["B", 1]]


def test_canonical_is_key_order_independent():
    assert canonical({"b": 1, "a": "権限"}) == '{"a": "権限", "b": 1}'
