"""Definitions that look like checks and that no check reads (ADR 0017)."""

from pathlib import Path

import pytest

from trs.cli import main
from trs.quint.ir import load_ir, module_of
from trs.unchecked import unchecked_findings

pytestmark = pytest.mark.quint
REPO = Path(__file__).parent.parent


def add(spec: Path, source: str) -> Path:
    head, _ = spec.read_text(encoding="utf-8").rsplit("}", 1)
    spec.write_text(f"{head}\n  {source}\n}}\n", encoding="utf-8")
    return spec


def subjects(spec: Path) -> list[str]:
    found = unchecked_findings(module_of(load_ir(spec), spec.stem))
    assert {f.kind for f in found} <= {"unchecked"}
    return [f.subject for f in found]


@pytest.mark.parametrize("source, name", [
    ("val inv_F: bool = false", "inv_F"),
    ("val InvF: bool = false", "InvF"),
    ("val Invariant_F: bool = false", "Invariant_F"),
    ("val Witnes_F: bool = false", "Witnes_F"),
    ("val NoDoubleSave: bool = not(saved)", "NoDoubleSave"),   # no prefix at all
    ("/// @Rule R-09 the tag is misspelled\n  pure val R09: bool = false", "R09"),
    ("/// @rule R-09 not a pure val\n  val R09: bool = false", "R09"),
    ("/// @rule R-09 an operator\n  pure def r09(i: Input): bool = false", "r09"),
    ("run example_F = initWith(Editor, Change).expect(false)", "example_F"),
    ("run TwinF = initWith(Editor, Change).expect(true)", "TwinF"),
])
def test_a_definition_no_check_reads_is_reported(settings_spec, source, name):
    assert subjects(add(settings_spec, source)) == [name]


@pytest.mark.parametrize("source", [
    "val Inv_F: bool = false",                                              # checked (and violated)
    "/// @rule R-09 on an invariant: the state side of a rule\n  val Inv_F: bool = false",
    "val saving: bool = ui == Saving\n  val Inv_F: bool = saving implies draft == Edited",  # a helper
    "pure val LIMIT = 3",                                                   # not a condition
    "pure def isViewer(i: Input): bool = i.role == Viewer",                 # takes arguments: not a check by itself
    "run retryTest = initWith(Editor, Change).expect(false)",               # `quint test` runs *Test by default
    "run setup = initWith(Editor, Change)\n  run setupTest = setup.then(edit)",
])
def test_what_a_check_or_another_definition_reads_is_not_reported(settings_spec, source):
    assert subjects(add(settings_spec, source)) == []


@pytest.mark.parametrize("spec", ["tests/fixtures/Settings.qnt", "selftest/Conform.qnt", "validation/spec/Booking.qnt"])
def test_the_specs_in_this_repository_have_none(spec):
    path = REPO / spec
    if not path.is_file():
        pytest.skip(f"{spec} is not part of this source tree")
    assert subjects(path) == []


def test_check_exits_1_on_a_false_invariant_whose_name_is_off(settings_spec, capsys):
    assert main(["check", str(add(settings_spec, "val inv_F: bool = false")), "--no-verify"]) == 1
    out = capsys.readouterr().out
    assert "[unchecked] inv_F: " in out
    assert "1 finding(s)" in out
