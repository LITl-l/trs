import pytest

from trs.check import Finding, dynamic_findings, run_verify
from trs.quint.ir import load_ir, module_of

pytestmark = pytest.mark.quint


def test_clean_spec_holds_and_witness_is_reached(settings_spec):
    mod = module_of(load_ir(settings_spec), "Settings")
    assert dynamic_findings(settings_spec, mod, max_steps=8) == []


def test_invariant_violation_is_reported(settings_spec, mutate):
    mutate(settings_spec, "| ViewerDenied => Rejected", "| ViewerDenied => Saved")
    mod = module_of(load_ir(settings_spec), "Settings")
    assert dynamic_findings(settings_spec, mod, max_steps=8) == [
        Finding("invariant", "Inv_ViewerNeverSaves", "violated within 8 steps"),
    ]


def test_unreachable_witness_is_reported(settings_spec, mutate):
    mutate(settings_spec, "val Witness_RetrySaved: bool = hadError and saved",
           "val Witness_RetrySaved: bool = hadError and saved and role == Viewer")
    mod = module_of(load_ir(settings_spec), "Settings")
    assert dynamic_findings(settings_spec, mod, max_steps=8) == [
        Finding("witness", "Witness_RetrySaved", "not reachable within 8 steps"),
    ]


def test_run_verify_outcomes(settings_spec):
    assert run_verify(settings_spec, "Settings", "Inv_KeepDraftOnError", 4) == "holds"
    assert run_verify(settings_spec, "Settings", "not(Witness_RetrySaved)", 8) == "violated"


def test_run_verify_passes_its_timeout_to_subprocess(settings_spec, monkeypatch):
    import subprocess

    seen = {}

    def fake(*a, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(a, 0, "[ok]", "")

    monkeypatch.setattr("trs.check.subprocess.run", fake)
    assert run_verify(settings_spec, "Settings", "Inv_X", 4, timeout=7) == "holds"
    assert seen["timeout"] == 7
