import pytest

from trs.check import Finding, static_findings
from trs.quint.ir import load_ir, module_of

pytestmark = pytest.mark.quint


def run(spec):
    return static_findings(spec, module_of(load_ir(spec), "Settings"))


def test_clean_spec_has_no_findings(settings_spec):
    assert run(settings_spec) == []


def test_gap_is_reported_as_a_cube(settings_spec, mutate):
    mutate(settings_spec,
           "| BasicSaved   => Set(Admin, Editor).contains(i.role) and i.net == NetOk",
           "| BasicSaved   => i.role == Admin and i.net == NetOk")
    assert run(settings_spec) == [Finding("gap", "{net: NetOk, op: *, role: Editor}", "no AC applies")]


def test_overlap_names_the_competing_acs(settings_spec, mutate):
    mutate(settings_spec, "| ViewerDenied => i.role == Viewer", "| ViewerDenied => i.role == Viewer or i.net == NetFail")
    found = run(settings_spec)
    assert {f.kind for f in found} == {"overlap"}
    assert len(found) == 6  # Admin/Editor x 3 ops with NetFail
    assert all(f.detail == "UC-01/AC-代替準正常-001, UC-01/AC-例外例外-001" for f in found)


def test_vacuous_ac(settings_spec, mutate):
    mutate(settings_spec, "| ViewerDenied => i.role == Viewer", "| ViewerDenied => i.role == Viewer and i.role == Admin")
    found = run(settings_spec)
    assert Finding("vacuous", "UC-01/AC-例外例外-001", "pre is never true") in found
    assert Finding("gap", "{net: *, op: *, role: Viewer}", "no AC applies") in found


def test_rule_violation(settings_spec, mutate):
    mutate(settings_spec, "| ViewerDenied => Rejected", "| ViewerDenied => Saved")
    assert run(settings_spec) == [Finding("rule", "R01", "R-01 does not hold")]
