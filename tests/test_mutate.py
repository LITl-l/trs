"""`trs mutate`: the parts of the spec no check pins down (ADR 0015)."""

import pytest

import trs.mutate as mutate_mod
from trs.check import Finding
from trs.cli import main
from trs.mutate import Mutant, mutants
from trs.quint.ir import load_ir, module_of

pytestmark = pytest.mark.quint


def _mutants(spec):
    return mutants(spec.read_text(encoding="utf-8"), module_of(load_ir(spec), "Settings"))


def test_mutants_change_one_answer_condition_or_update(settings_spec):
    found = _mutants(settings_spec)
    whats = [m.what for m in found]
    # post: each answer swapped for every other unit constructor of Result
    assert [w for w in whats if w.startswith("post ")] == [
        "post BasicSaved: Saved -> KeptWithError", "post BasicSaved: Saved -> Rejected",
        "post NetFailKept: KeptWithError -> Saved", "post NetFailKept: KeptWithError -> Rejected",
        "post ViewerDenied: Rejected -> Saved", "post ViewerDenied: Rejected -> KeptWithError",
    ]
    # pre: one top-level conjunct dropped; a single condition is left alone
    assert [w for w in whats if w.startswith("pre ")] == [
        "pre BasicSaved: without `Set(Admin, Editor).contains(i.role)`", "pre BasicSaved: without `i.net == NetOk`",
        "pre NetFailKept: without `Set(Admin, Editor).contains(i.role)`", "pre NetFailKept: without `i.net == NetFail`",
    ]
    updates = [w for w in whats if "' = " in w]
    assert "save: ui' = ui instead of `Saving`" in updates
    assert "respond: hadError' = hadError instead of `true`" in updates
    assert not any(w.startswith(("init", "initWith")) for w in updates)  # the init closure keeps its values
    assert not any(" instead of `role`" in w for w in updates)            # `x' = x` has nothing to drop
    assert len(found) == 18


def test_each_mutant_is_the_spec_with_one_change(settings_spec):
    src = settings_spec.read_text(encoding="utf-8")
    m = next(m for m in _mutants(settings_spec) if m.what == "post ViewerDenied: Rejected -> KeptWithError")
    assert m.source == src.replace("| ViewerDenied => Rejected", "| ViewerDenied => KeptWithError")
    assert src.splitlines()[m.line - 1].strip() == "| ViewerDenied => Rejected"
    m = next(m for m in _mutants(settings_spec) if m.what == "pre BasicSaved: without `i.net == NetOk`")
    assert m.source == src.replace("contains(i.role) and i.net == NetOk", "contains(i.role)")


def test_strings_and_comments_are_not_mutated(settings_spec):
    text = settings_spec.read_text(encoding="utf-8").rstrip()
    settings_spec.write_text(text[:-1] + '  // x\' = 1 and y\n  pure val Note = "draft\' = Empty"\n}\n',
                             encoding="utf-8")
    assert len(_mutants(settings_spec)) == 18


def test_a_mutant_that_is_not_valid_quint_is_skipped(settings_spec):
    mod = module_of(load_ir(settings_spec), "Settings")
    broken = Mutant(1, "broken", settings_spec.read_text(encoding="utf-8").replace("pure def post", "pure def"))
    assert mutate_mod._try(settings_spec, mod.name, broken, []) == ("invalid", "")


def test_verify_checks_only_the_survivors(settings_spec, monkeypatch):
    """With --verify the survivors go through Inv_*/Witness_*; a new dynamic finding kills one."""
    calls = []
    monkeypatch.setattr(mutate_mod, "_findings", lambda spec, mod: [])  # every mutant survives the static pass

    def dynamic(spec, mod, max_steps):
        calls.append(spec)
        killed = "hadError' = true" not in spec.read_text(encoding="utf-8")  # only that mutant drops it
        return [Finding("witness", "Witness_RetrySaved", "not reachable")] if killed else []

    monkeypatch.setattr(mutate_mod, "dynamic_findings", dynamic)
    r = mutate_mod.mutate(settings_spec, module_of(load_ir(settings_spec), "Settings"), jobs=4, verify=True)
    assert len(calls) == 1 + 18  # the baseline, then each survivor once
    assert [(m.what, kinds) for m, kinds in r.killed] == [
        ("respond: hadError' = hadError instead of `true`", ["witness"])]
    assert len(r.survived) == 17 and not r.invalid and not r.stopped


def test_cli_reports_the_survivors_and_exits_0(settings_spec, capsys):
    assert main(["mutate", str(settings_spec)]) == 0
    out = capsys.readouterr().out
    assert "mutants: 18\n" in out
    assert "killed: 15 (by example 11, overlap 4, rule 1, twin 4)\n" in out
    assert "survived: 3 (no static checks and examples noticed)\n" in out
    assert out.endswith(
        "  [survivor] line 74 post ViewerDenied: Rejected -> KeptWithError\n"
        "  [survivor] line 146 respond: hadError' = hadError instead of `true`\n"
        "  [survivor] line 147 respond: ui' = ui instead of `Denied`\n")
