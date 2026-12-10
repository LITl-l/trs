"""trs check: what conform would trip over when it replays generated steps, found on the model alone."""

import pytest

from trs.check import replay_findings
from trs.cli import main
from trs.quint.ir import load_ir, module_of

pytestmark = pytest.mark.quint


def run(spec):
    return replay_findings(spec, module_of(load_ir(spec), "Settings"))


def test_clean_spec_replays_as_generated(settings_spec):
    assert run(settings_spec) == []


def test_spec_without_state_has_nothing_to_replay(tmp_path):
    spec = tmp_path / "Table.qnt"
    spec.write_text("module Table {\n  action init = true\n  action step = true\n}\n", encoding="utf-8")
    assert replay_findings(spec, module_of(load_ir(spec), "Table")) == []


def test_state_without_observe_is_reported(settings_spec):
    text = settings_spec.read_text(encoding="utf-8")
    settings_spec.write_text(text.replace("  /// @observe\n", ""), encoding="utf-8")
    [f] = run(settings_spec)
    assert (f.kind, f.subject) == ("unobserved", "Settings")
    assert "draft, hadError, op, role, saved, ui" in f.detail


def test_pick_named_unlike_any_parameter_is_unreplayable(settings_spec, mutate):
    mutate(settings_spec, "    nondet n = NETS.oneOf()\n    respond(n),", "    nondet x = NETS.oneOf()\n    respond(x),")
    [f] = run(settings_spec)
    assert f.kind == "unreplayable" and f.subject.endswith(" respond")
    assert "picks ['x']" in f.detail


def test_inline_branch_of_step_is_unreplayable(settings_spec, mutate):
    mutate(settings_spec, "    retry,\n  }",
           "    all { ui == ErrorShown, ui' = Saving, role' = role, op' = op, draft' = draft, saved' = saved,"
           " hadError' = hadError },\n  }")
    [f] = run(settings_spec)
    assert f.kind == "unreplayable" and f.subject.endswith(" (unnamed)")
    assert "not a named action" in f.detail


def test_action_handed_a_value_derived_from_a_pick_diverges(settings_spec, mutate):
    # The trace records the pick o; Quint ran initWith(r, Change) for viewers, trs would run initWith(r, o).
    mutate(settings_spec, "    initWith(r, o)\n  }", "    initWith(r, if (r == Viewer) Change else o)\n  }")
    [f] = run(settings_spec)
    assert f.kind == "unreplayable" and f.subject.endswith(" init")
    assert f.detail.startswith("initWith(Viewer, ") and 'the generated trace has op = "Change"' in f.detail


def test_rejection_and_later_divergence_are_both_reported(settings_spec, mutate):
    mutate(settings_spec, "  action initWith(r: Role, o: Op): bool = all {\n    role' = r,",
           "  action initWith(r: Role, o: Op): bool = all {\n    r != Viewer or o == Change,\n    role' = r,")
    mutate(settings_spec, "    initWith(r, o)\n  }",
           "    if (r != Viewer or o == Change) initWith(r, o) else initWith(r, Change)\n  }")
    mutate(settings_spec, "    respond(n),", "    respond(if (n == NetOk) NetFail else NetOk),")
    found = run(settings_spec)
    assert sorted(f.subject.rsplit(" ", 1)[1] for f in found) == ["init", "respond"]
    [rejected] = [f for f in found if f.subject.endswith(" init")]
    assert rejected.detail.startswith("the model rejects initWith(Viewer, ")


def test_check_reports_an_unreplayable_step_and_exits_one(settings_spec, mutate, capsys):
    mutate(settings_spec, "    nondet n = NETS.oneOf()\n    respond(n),", "    nondet x = NETS.oneOf()\n    respond(x),")
    assert main(["check", str(settings_spec), "--no-verify"]) == 1
    assert "[unreplayable]" in capsys.readouterr().out
