"""`trs report`: checked, compared, assumed, not covered (ADR 0016)."""

import json
import shlex

import pytest

from trs.check import Finding, StaticFacts
from trs.cli import main
from trs.conform import StatefulResult
from trs.quint.ir import load_ir, module_of
from trs.report import check_record, conform_record, render

pytestmark = pytest.mark.quint


def _section(out: str, title: str) -> list[str]:
    """The items of one `## title` section."""
    lines = out.split(f"## {title}\n\n", 1)[1].split("\n\n", 1)[0].splitlines()
    return [line.removeprefix("- ") for line in lines]


def test_check_and_conform_records_make_the_four_parts(settings_spec, settings_adapter, unguarded, tmp_path, capsys):
    check, conform = tmp_path / "check.json", tmp_path / "conform.json"
    assert main(["check", str(settings_spec), "--no-verify", "--json", str(check)]) == 0
    assert main(unguarded(["conform", str(settings_spec), "--adapter", shlex.join(settings_adapter()),
                           "--seed", "7", "--traces", "5", "--json", str(conform)])) == 0
    assert json.loads(check.read_text())["inputs"] == 18
    capsys.readouterr()
    assert main(["report", str(settings_spec), "--check", str(check), "--conform", str(conform)]) == 0
    out = capsys.readouterr().out
    assert out.startswith("# trs report: Settings (Settings.qnt)\n\n## Findings (0)\n\nNone.\n")
    assert _section(out, "Checked on the spec (`trs check`)") == [
        "Decision table: each of the 18 inputs in ALL_INPUTS matches exactly one AC, and each of the 3 ACs matches "
        "some input",
        "Rules hold for every input: R-01 (R01)",
        "Examples hold: Example_RetrySaves",
        "Twins are rejected: Twin_ViewerSaves",
        "conform can replay the steps of generated traces on the model (20 traces up to 10 steps)",
    ]
    compared = _section(out, "Compared with the implementation (`trs conform`)")
    assert compared[0] == ("Decision table: the implementation answers each of the 18 inputs as decide does, "
                           "asked twice in opposite orders")
    assert compared[1] == ("State: 6 runs (5 traces, 1 example) compared at every step on draft, saved, ui, "
                           "each replayed twice after reset")
    assert compared[2].startswith("Steps sent: edit ")
    assert compared[-1] == "Examples compared: Example_RetrySaves"
    assert "The inputs are the 18 in ALL_INPUTS" in _section(out, "Assumed (nothing above checks these)")
    assert _section(out, "Not covered") == [
        "Inv_* and Witness_* on the spec (check ran with --no-verify): Inv_KeepDraftOnError, Inv_ViewerNeverSaves, "
        "Witness_RetrySaved",
        "State variables never compared with the implementation (no @observe): hadError, op, role",
    ]


def test_an_item_with_a_finding_is_listed_only_as_a_finding(settings_spec, mutate, tmp_path, capsys):
    mutate(settings_spec, "| ViewerDenied => Rejected", "| ViewerDenied => Saved")
    check = tmp_path / "check.json"
    assert main(["check", str(settings_spec), "--no-verify", "--json", str(check)]) == 1
    capsys.readouterr()
    assert main(["report", str(settings_spec), "--check", str(check)]) == 0
    out = capsys.readouterr().out
    findings = _section(out, "Findings (2)")
    assert "check: [rule] R01: R-01 does not hold" in findings
    assert any(f.startswith("check: [twin] Twin_ViewerSaves: the spec accepts this wrong answer") for f in findings)
    checked = _section(out, "Checked on the spec (`trs check`)")
    assert not any(c.startswith(("Rules hold", "Twins are rejected")) for c in checked)
    assert "The implementation (no `trs conform --json` record)" in _section(out, "Not covered")
    assert out.endswith("An item with a finding is listed under Findings only.\n")


def test_render_reads_the_depth_actions_and_sandbox(settings_spec):
    mod = module_of(load_ir(settings_spec), "Settings")
    facts = StaticFacts(18, ["UC-01/AC-1", "UC-01/AC-2", "UC-01/AC-3"], {"R01": "R-01"})
    check = check_record(settings_spec, mod, [Finding("witness", "Witness_RetrySaved", "not reachable within 6 steps")],
                         facts, max_steps=10, verify=True, reach=6, replay_traces=20)
    result = StatefulResult([], [], {"Witness_RetrySaved": 0}, 2, steps={"edit": 2}, replayed={"edit"})
    conform = conform_record(settings_spec, mod, [], traces=2, max_steps=4, seed=3, search_samples=0, sandbox="off",
                             inputs=None, result=result)
    out = render(settings_spec, mod, check, conform)
    checked = _section(out, "Checked on the spec (`trs check`)")
    assert "Invariants hold within 6 steps: Inv_KeepDraftOnError, Inv_ViewerNeverSaves" in checked
    assert not any(c.startswith("Witnesses") for c in checked)
    assumed = _section(out, "Assumed (nothing above checks these)")
    assert "Inv_* and Witness_* were checked up to 6 steps (--max-steps 10): a longer path is not seen" in assumed
    assert "The adapter ran outside the sandbox (--no-sandbox): it could read the spec and records" in assumed
    uncovered = _section(out, "Not covered")
    assert ("Actions with parameters that no compared step took, directly or through another action: initWith, "
            "respond") in uncovered
    assert "The decision table on the implementation (conform compared no inputs)" in uncovered
    assert not any(c.startswith("Witnesses held") for c in _section(out, "Compared with the implementation "
                                                                        "(`trs conform`)"))


def test_a_record_of_another_version_of_the_spec_is_refused(settings_spec, mutate, tmp_path, capsys):
    mod = module_of(load_ir(settings_spec), "Settings")
    path = tmp_path / "check.json"
    path.write_text(json.dumps(check_record(settings_spec, mod, [], StaticFacts(18, [], {}), max_steps=10,
                                            verify=False, reach=None, replay_traces=20)))
    assert main(["report", str(settings_spec), "--conform", str(path)]) == 2
    assert "not a `trs conform --json` record" in capsys.readouterr().err
    mutate(settings_spec, "| ViewerDenied => Rejected", "| ViewerDenied => Saved")
    assert main(["report", str(settings_spec), "--check", str(path)]) == 2
    assert "made from another version of Settings.qnt: run `trs check` again" in capsys.readouterr().err
    assert main(["report", str(settings_spec)]) == 2
    assert "nothing to report" in capsys.readouterr().err
