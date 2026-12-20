"""`run Example_*` and `run Twin_*`: concrete examples in the spec (ADR 0014)."""

import shlex

import pytest

from trs.check import Finding
from trs.cli import main
from trs.examples import Call, example_findings, examples
from trs.quint.ir import load_ir, module_of

pytestmark = pytest.mark.quint

EXTRA = """
  run Example_Disabled = initWith(Admin, Add).then(save)
  run Example_WrongAnswer = initWith(Admin, Add).then(edit).expect(draft == Empty)
  run Example_SaveIsNotYetEnabled = initWith(Admin, Add).then(save.fail())
  run Example_EditIsEnabled = initWith(Admin, Add).then(edit.fail())
  run Example_Random = initWith(Admin, Add).then(step)
  run Twin_Stops = initWith(Admin, Add).then(save).expect(saved)
  run Twin_Right = initWith(Admin, Add).then(edit).expect(draft == Edited)
  run Twin_NoExpect = initWith(Admin, Add).then(edit)
  pure val Example_NotARun = 1
}
"""


def with_extra(spec):
    text = spec.read_text(encoding="utf-8").rstrip()
    assert text.endswith("}")
    spec.write_text(text[:-1] + EXTRA, encoding="utf-8")
    return module_of(load_ir(spec), "Settings")


def test_runs_are_read_as_action_calls(settings_spec):
    runs, bad = examples(with_extra(settings_spec))
    by_name = {ex.name: ex for ex in runs}
    retry = by_name["Example_RetrySaves"]
    assert retry.kind == "example" and retry.expects and not retry.last_fails
    assert retry.calls[0] == Call("initWith", ("Editor", "Change"))
    assert [c.action for c in retry.calls] == ["initWith", "edit", "save", "respond", "retry", "respond"]
    assert by_name["Example_SaveIsNotYetEnabled"].last_fails
    assert by_name["Twin_ViewerSaves"].kind == "twin"
    assert {f.subject: f.detail for f in bad} == {
        "Example_Random": "not a fixed sequence of action calls: step picks its values itself (nondet): call the "
                          "action that takes them as parameters",
        "Twin_NoExpect": "a twin ends in .expect(...) with the wrong answer, and has no fail",
        "Example_NotARun": "declare it with `run`, not `pureval`",
    }


def test_the_fixture_examples_hold_and_its_twin_is_rejected(settings_spec):
    assert example_findings(settings_spec, module_of(load_ir(settings_spec), "Settings")) == []


def test_check_reports_what_does_not_hold(settings_spec):
    found = example_findings(settings_spec, with_extra(settings_spec))
    assert [f for f in found if f.subject not in ("Example_Random", "Twin_NoExpect", "Example_NotARun")] == [
        Finding("example", "Example_Disabled", "step 2 save is not enabled"),
        Finding("example", "Example_WrongAnswer", "its expect does not hold after 2 steps"),
        Finding("example", "Example_EditIsEnabled", "step 2 edit is enabled, but the example says it is not (fail)"),
        Finding("twin", "Twin_Stops", "step 2 save is not enabled: the twin stops before its expect, so it does not "
                                      "show the spec rejects the answer"),
        Finding("twin", "Twin_Right", "the spec accepts this wrong answer: its expect holds"),
    ]


def test_a_spec_that_stops_deciding_accepts_the_twin(settings_spec, mutate):
    mutate(settings_spec, "| ViewerDenied => Rejected", "| ViewerDenied => Saved")
    found = example_findings(settings_spec, module_of(load_ir(settings_spec), "Settings"))
    assert Finding("twin", "Twin_ViewerSaves", "the spec accepts this wrong answer: its expect holds") in found


def test_check_cli_reports_examples_without_apalache(settings_spec, mutate, capsys):
    mutate(settings_spec, ".expect(saved and ui == Done)", ".expect(saved and ui == ErrorShown)")
    assert main(["check", str(settings_spec), "--no-verify"]) == 1
    assert "[example] Example_RetrySaves: its expect does not hold after 6 steps" in capsys.readouterr().out


def test_conform_sends_the_example_every_time(settings_spec, settings_adapter, capsys, unguarded):
    # Two-step traces cannot reach a retry; the example does, and is sent as `init` (the name Quint records for a
    # step initWith replays), which the reference adapter knows.
    argv = ["conform", str(settings_spec), "--traces", "2", "--max-steps", "2", "--seed", "1",
            "--search-samples", "0"]
    assert main(unguarded([*argv, "--adapter", shlex.join(settings_adapter())])) == 0
    assert "examples: Example_RetrySaves" in capsys.readouterr().out
    assert main(unguarded([*argv, "--adapter", shlex.join(settings_adapter("retry-loses-save"))])) == 1
    assert '[mismatch] Example_RetrySaves step 6 respond{"n": "NetOk"}' in capsys.readouterr().out
