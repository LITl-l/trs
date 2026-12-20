import pytest

import subprocess

from trs.check import Finding, Verdict, dynamic_findings, run_verify, verify
from trs.errors import QuintError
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
    seen = {}

    def fake(*a, **kw):
        seen.update(kw)
        return subprocess.CompletedProcess(a, 0, "[ok]", "")

    monkeypatch.setattr("trs.check.subprocess.run", fake)
    assert run_verify(settings_spec, "Settings", "Inv_X", 4, timeout=7) == "holds"
    assert seen["timeout"] == 7


# Every path stops after 2 steps: Apalache reports that with the same [violation] as a counterexample.
DEAD = """module Dead {
  var x: int
  action init = all { x' = 0 }
  action step = all { x < 2, x' = x + 1 }
  val Inv_Small: bool = x < 5
  val Witness_One: bool = x == 1
  val Witness_Big: bool = x == 7
}
"""


def test_deadlock_is_not_a_violation_and_bounds_what_was_checked(tmp_path):
    spec = tmp_path / "Dead.qnt"
    spec.write_text(DEAD, encoding="utf-8")
    assert verify(spec, "Dead", "true", 10) == Verdict("deadlock", 2)
    assert verify(spec, "Dead", "not(Witness_One)", 10) == Verdict("violated")  # reached before the deadlock
    # Before ADR 0013, Witness_Big counted as reached (the deadlock read as a violation of its negation), and
    # Inv_Small as violated.
    assert dynamic_findings(spec, module_of(load_ir(spec), "Dead"), max_steps=10) == [
        Finding("deadlock", "step", "no path takes 10 steps: every one stops after 2, so Inv_* and Witness_* are "
                                    "checked only that far"),
        Finding("witness", "Witness_Big", "not reachable within 2 steps"),
    ]


def test_init_without_a_state_is_reported_once(tmp_path):
    spec = tmp_path / "NoInit.qnt"
    spec.write_text("""module NoInit {
  var x: int
  action init = { nondet v = Set(1, 2).oneOf() all { v > 5, x' = v } }
  action step = x' = x + 1
  val Inv_Big: bool = x > 100
}
""", encoding="utf-8")
    assert dynamic_findings(spec, module_of(load_ir(spec), "NoInit"), max_steps=10) == [
        Finding("deadlock", "init", "init has no state: every Inv_* would hold and no Witness_* be reached"),
    ]


def test_a_checker_that_holds_everything_fails_the_canary(settings_spec, monkeypatch):
    mod = module_of(load_ir(settings_spec), "Settings")
    monkeypatch.setattr("trs.check.subprocess.run",
                        lambda *a, **kw: subprocess.CompletedProcess(a, 0, "[ok] No violation found", ""))
    with pytest.raises(QuintError, match="canary"):
        dynamic_findings(settings_spec, mod, max_steps=8)


@pytest.mark.parametrize("out, verdict", [
    ("Step 0: picking\nStep 1: picking\nStep 2: Transition #0 is disabled\n[violation] Found an issue\n"
     "error: reached a deadlock", Verdict("deadlock", 1)),
    ("Step 0: Transition #0 is disabled\n[violation] Found an issue\nerror: reached a deadlock",
     Verdict("deadlock", -1)),
    ("[violation] Found an issue\nerror: found a counterexample", Verdict("violated")),
    ("[ok] No violation found", Verdict("holds")),
])
def test_verify_reads_the_outcome(settings_spec, monkeypatch, out, verdict):
    code = 0 if verdict.outcome == "holds" else 1
    monkeypatch.setattr("trs.check.subprocess.run", lambda *a, **kw: subprocess.CompletedProcess(a, code, out, ""))
    assert verify(settings_spec, "Settings", "Inv_X", 4) == verdict
