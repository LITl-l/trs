"""`trs adapter describe`: the spec's adapter protocol as JSON Schema (ADR 0011)."""

import json

import pytest

from conftest import FIXTURES
from trs.adapter import PROTOCOL_VERSION, Adapter
from trs.cli import main
from trs.conform import _args
from trs.describe import describe
from trs.errors import QuintError
from trs.jsondata import JsonObject, arr, at, obj, text
from trs.protocol import Map, Prim, Record, Seq, Sum, Tuple, json_schema
from trs.quint.ir import load_ir, module_of
from trs.quint.itf import generate_traces, load_steps

jsonschema = pytest.importorskip("jsonschema")

INT, STR = Prim("int"), Prim("str")


def valid(schema: JsonObject, ref: str, instance: object) -> bool:
    """Whether `instance` matches `#/$defs/<ref>` of the described protocol."""
    v = jsonschema.Draft202012Validator({**schema, "$ref": f"#/$defs/{ref}"})
    return v.is_valid(instance)


def steps_of(schema: JsonObject) -> dict[str, JsonObject]:
    """The step request schemas, by action name."""
    return {text(s, "properties", "action", "const"): obj(s) for s in arr(schema, "$defs", "step", "oneOf")}


def test_types_become_json_schema():
    assert json_schema(Prim("bool")) == {"type": "boolean"}
    assert json_schema(Sum((("A", None), ("B", None)))) == {"enum": ["A", "B"]}
    assert json_schema(Seq("set", INT)) == {"type": "array", "items": {"type": "integer"}, "uniqueItems": True}
    assert json_schema(Seq("list", INT)) == {"type": "array", "items": {"type": "integer"}}


@pytest.mark.parametrize("t, good, bad", [
    (Record((("n", INT), ("s", STR))), {"n": 1, "s": "x"}, {"n": 1}),
    (Record((("n", INT),)), {"n": 1}, {"n": 1, "x": 2}),
    (Tuple((INT, STR)), [1, "x"], [1]),
    (Map(STR, INT), [["a", 1]], {"a": 1}),
    (Map(STR, INT), [], [["a"]]),
    (Seq("set", INT), [1, 2], [1, 1]),
    (Sum((("Circle", INT), ("Square", None))), {"tag": "Circle", "value": 2}, "Circle"),
    (Sum((("Circle", INT), ("Square", None))), "Square", {"tag": "Square", "value": 1}),
    (Sum((("Circle", INT),)), {"tag": "Circle", "value": 2}, {"tag": "Circle", "value": "r"}),
])
def test_schema_accepts_the_json_form_and_rejects_others(t, good, bad):
    v = jsonschema.Draft202012Validator(json_schema(t))
    assert v.is_valid(good) and not v.is_valid(bad)


@pytest.fixture(scope="module")
def described(tmp_path_factory):
    """Described once: each describe runs quint."""
    spec = tmp_path_factory.mktemp("spec") / "Settings.qnt"
    spec.write_text((FIXTURES / "Settings.qnt").read_text(encoding="utf-8"), encoding="utf-8")
    mod = module_of(load_ir(spec), "Settings")
    return spec, mod, describe(spec, mod)


@pytest.mark.quint
class TestSettings:

    def test_document_names_the_protocol_version(self, described):
        _, _, schema = described
        jsonschema.Draft202012Validator.check_schema(schema)
        assert schema["x-trs-protocol"] == PROTOCOL_VERSION
        assert schema["$schema"] == "https://json-schema.org/draft/2020-12/schema"

    def test_steps_carry_the_names_quint_records(self, described):
        _, _, schema = described
        steps = steps_of(schema)
        assert sorted(steps) == ["edit", "init", "respond", "retry", "save"]  # not initWith: Quint records init
        assert at(steps["init"], "properties", "args", "properties") == {
            "r": {"enum": ["Admin", "Editor", "Viewer"]}, "o": {"enum": ["Add", "Change", "Delete"]}}
        assert steps["init"]["description"] == "the model replays this step with initWith"
        assert at(steps["respond"], "properties", "args", "required") == ["n"]

    def test_what_conform_sends_and_the_reference_adapter_answers_matches(self, described, settings_adapter,
                                                                          tmp_path):
        spec, mod, schema = described
        with Adapter(settings_adapter()) as ad:
            for path in generate_traces(spec, mod.name, 5, 10, 3, tmp_path):
                assert valid(schema, "request", {"type": "reset"})
                ad.reset()
                for step in load_steps(path):
                    msg: JsonObject = {"type": "step", "action": step.action, "args": _args(step)}
                    assert valid(schema, "request", msg), msg
                    assert valid(schema, "stepReply", ad.request(msg))
            case: JsonObject = {"type": "case", "input": {"role": "Viewer", "op": "Add", "net": "NetOk"}}
            assert valid(schema, "request", case)
            assert valid(schema, "caseReply", ad.request(case))

    def test_wrong_shapes_do_not_match(self, described):
        _, _, schema = described
        assert not valid(schema, "stepReply", {"observation": {"draft": "Empty", "saved": 0, "ui": "Editing"}})
        assert not valid(schema, "stepReply", {"observation": {"saved": False, "ui": "Editing"}})
        assert not valid(schema, "caseReply", {"observation": 1})
        assert not valid(schema, "request", {"type": "step", "action": "init", "args": {"r": "Admin"}})
        assert valid(schema, "errorReply", {"error": "boom"})


@pytest.mark.quint
def test_unseen_action_with_arguments_is_listed_with_a_note(settings_spec, mutate):
    mutate(settings_spec, "  action retry = all {", """  action rename(k: Op): bool = all {
    role' = role, op' = k, ui' = ui, draft' = draft, saved' = saved, hadError' = hadError,
  }

  action retry = all {""")
    schema = describe(settings_spec, module_of(load_ir(settings_spec), "Settings"), traces=3)
    unseen = steps_of(schema)["rename"]
    assert text(unseen, "description").startswith("not seen in the generated traces (3 traces, seed 0")
    assert at(unseen, "properties", "args", "properties") == {"k": {"enum": ["Add", "Change", "Delete"]}}


STATELESS = """module Price {
  type Size = Small | Large
  type Item = { size: Size, tags: Set[str], qty: int }
  type Quote = Free | Cost(int)
  pure val ALL_INPUTS: Set[Item] = Set({ size: Small, tags: Set(), qty: 1 })
  pure def decide(i: Item): Quote = if (i.qty > 5) Cost(i.qty) else Free
  var n: int  // not @observe: nothing stateful to compare
  action init = n' = 0
  action step = n' = n
}
"""


@pytest.mark.quint
def test_stateless_spec_has_cases_and_no_steps(tmp_path):
    spec = tmp_path / "Price.qnt"
    spec.write_text(STATELESS, encoding="utf-8")
    schema = describe(spec, module_of(load_ir(spec), "Price"))
    defs = obj(schema, "$defs")
    assert "step" not in defs and "stepReply" not in defs
    assert valid(schema, "request", {"type": "case", "input": {"size": "Large", "tags": ["a"], "qty": 9}})
    assert valid(schema, "caseReply", {"observation": {"tag": "Cost", "value": 9}})
    assert not valid(schema, "caseReply", {"observation": "Cost"})
    assert not valid(schema, "request", {"type": "step", "action": "init", "args": {}})


@pytest.mark.quint
def test_spec_without_protocol_is_an_error(tmp_path):
    spec = tmp_path / "Empty.qnt"
    spec.write_text("module Empty { var n: int\n action init = n' = 0\n action step = n' = n }\n", encoding="utf-8")
    with pytest.raises(QuintError, match="nothing to describe"):
        describe(spec, module_of(load_ir(spec), "Empty"))


@pytest.mark.quint
def test_cli_prints_the_schema(settings_spec, capsys):
    assert main(["adapter", "describe", str(settings_spec), "--traces", "3"]) == 0
    schema = json.loads(capsys.readouterr().out)
    assert schema["x-trs-module"] == "Settings" and "case" in obj(schema, "$defs")


@pytest.mark.quint
def test_step_conform_cannot_replay_is_an_error(settings_spec, mutate):
    mutate(settings_spec, "  action step = any {\n    edit,", """  action step = any {
    all { ui == Editing, draft' = Edited, role' = role, op' = op, ui' = ui, saved' = saved, hadError' = hadError },""")
    with pytest.raises(QuintError, match="reports this as unreplayable"):
        describe(settings_spec, module_of(load_ir(settings_spec), "Settings"), traces=3)
