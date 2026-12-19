"""`trs adapter init`: a typed Python adapter scaffold (ADR 0011)."""

import json
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import FIXTURES
from trs.cli import main
from trs.describe import StepKind
from trs.protocol import Prim, Record, Sum
from trs.quint.ir import load_ir, module_of
from trs.scaffold import _snake, render

EXAMPLE = Path(__file__).parents[1] / "examples" / "adapter" / "settings.py"
TY = shutil.which("ty")
needs_ty = pytest.mark.skipif(TY is None, reason="ty is not installed (it is in the devShell)")

# Sums with payloads, a map, a tuple, a list, a record with a field named like a Python keyword, and a sum that is
# received in args and returned in observations.
SHAPES = """module Shapes {
  type Color = Red | Green
  type Shape = Circle(int) | Rect({ w: int, h: int }) | Dot
  type Tint = Plain | Tinted(Color)
  type Input = { shape: Shape, tint: Tint }

  pure val ALL_INPUTS: Set[Input] =
    tuples(Set(Circle(1), Rect({ w: 1, h: 2 }), Dot), Set(Plain, Tinted(Red))).map(p => { shape: p._1, tint: p._2 })
  pure def decide(i: Input): Tint = i.tint

  /// @observe
  var shapes: Set[Shape]
  /// @observe
  var colors: Color -> int
  /// @observe
  var last: (Color, Tint)
  /// @observe
  var log: List[str]
  /// @observe
  var flags: { from: bool, n: int }

  action init = all {
    shapes' = Set(), colors' = Map(Red -> 0, Green -> 0), last' = (Red, Plain), log' = [],
    flags' = { from: false, n: 0 },
  }
  action paint(c: Color, t: Tint): bool = all {
    colors' = colors.setBy(c, x => x + 1), last' = (c, t), shapes' = shapes, log' = log.append("paint"),
    flags' = { from: true, n: flags.n + 1 },
  }
  action add(s: Shape): bool = all {
    shapes' = shapes.union(Set(s)), colors' = colors, last' = last, log' = log.append("add"), flags' = flags,
  }
  action step = any {
    nondet c = Set(Red, Green).oneOf()
    nondet t = Set(Plain, Tinted(Red), Tinted(Green)).oneOf()
    paint(c, t),
    nondet s = Set(Circle(1), Rect({ w: 1, h: 2 }), Dot).oneOf()
    add(s),
  }
}
"""

# A finished adapter made from the unedited scaffold: it fills the TODOs by replacing the scaffold's functions,
# the way an edit of the file would. The implementation names its states in its own words ("editing", "error"),
# so the concrete -> abstract mapping does real work.
FILLED = """
import importlib.util
import sys

spec = importlib.util.spec_from_file_location("scaffold", sys.argv[1])
a = importlib.util.module_from_spec(spec)
spec.loader.exec_module(a)
BUG = sys.argv[2:]

state = {}
UI = {"Editing": "editing", "Saving": "saving", "ErrorShown": "error", "Done": "done", "Denied": "denied"}


def decide(role, net):
    if role == "Viewer":
        return "Rejected"
    return "Saved" if net == "NetOk" else "KeptWithError"


def respond(n):
    result = decide(state["role"], n)
    state["ui"] = {"Saved": "done", "KeptWithError": "error", "Rejected": "denied"}[result]
    state["saved"] = state["saved"] or result == "Saved"


a.reset = state.clear
a.do_init = lambda r, o: state.update(role=r, ui="editing", draft="empty", saved=False)
a.do_edit = lambda: state.update(draft="edited")
a.do_save = lambda: state.update(ui="loading" if BUG == ["loading"] else "saving")
a.do_retry = lambda: state.update(ui="saving")
a.do_respond = respond
a.means_ui = lambda v, s: s == UI[v]
a.means_draft = lambda v, s: s == v.lower()
a.means_result = lambda v, s: s == v
a.observe = lambda: {"draft": a.draft_of(state["draft"]), "saved": state["saved"], "ui": a.ui_of(state["ui"])}
a.case = lambda i: a.result_of(decide(i["role"], i["net"]))
a.main()
"""


def ty_check(path: Path) -> subprocess.CompletedProcess[str]:
    assert TY is not None
    return subprocess.run([TY, "check", "--no-progress", str(path)], capture_output=True, text=True,
                          cwd=path.parent)


def exchange(adapter: Path, *messages: object) -> list[dict[str, object]]:
    lines = "".join(json.dumps(m) + "\n" for m in messages)
    out = subprocess.run([sys.executable, str(adapter)], input=lines, capture_output=True, text=True, check=True)
    return [json.loads(line) for line in out.stdout.splitlines()]


def test_type_names_become_function_names():
    assert [_snake(n) for n in ("Ui", "SortOrder", "HTTPStatus", "Op2")] == ["ui", "sort_order", "http_status", "op2"]


@pytest.fixture(scope="module")
def settings_scaffold(tmp_path_factory) -> Path:
    """Generated once: each init runs quint."""
    root = tmp_path_factory.mktemp("settings")
    (root / "spec").mkdir()
    spec = root / "spec" / "Settings.qnt"
    spec.write_text((FIXTURES / "Settings.qnt").read_text(encoding="utf-8"), encoding="utf-8")
    out = root / "adapter" / "adapter.py"
    out.parent.mkdir()
    assert main(["adapter", "init", str(spec), "-o", str(out)]) == 0
    return out


@pytest.fixture(scope="module")
def shapes_scaffold(tmp_path_factory) -> Path:
    root = tmp_path_factory.mktemp("shapes")
    spec = root / "Shapes.qnt"
    spec.write_text(SHAPES, encoding="utf-8")
    out = root / "adapter.py"
    assert main(["adapter", "init", str(spec), "-o", str(out)]) == 0
    return out


@pytest.mark.quint
class TestSettings:
    def test_is_the_example_in_the_repository(self, settings_scaffold):
        assert settings_scaffold.read_text(encoding="utf-8") == EXAMPLE.read_text(encoding="utf-8"), (
            "the scaffold changed: regenerate the example with "
            "`trs adapter init tests/fixtures/Settings.qnt -o examples/adapter/settings.py --force`")

    def test_has_one_function_per_step_quint_records(self, settings_scaffold):
        text = settings_scaffold.read_text(encoding="utf-8")
        for f in ("def do_init(r: Role, o: Op)", "def do_edit()", "def do_save()", "def do_respond(n: Net)",
                  "def do_retry()"):
            assert f in text
        assert "The model replays it with initWith." in text

    def test_maps_each_value_once_in_each_direction(self, settings_scaffold):
        text = settings_scaffold.read_text(encoding="utf-8")
        assert "def concrete_net(v: Net) -> object:" in text and 'raise NotImplementedError("Net.NetFail")' in text
        assert "def ui_of(state: object) -> Ui | Unmapped:" in text
        assert 'raise NotImplementedError("Ui.ErrorShown")' in text

    @needs_ty
    def test_passes_ty_as_generated(self, settings_scaffold):
        result = ty_check(settings_scaffold)
        assert result.returncode == 0, result.stdout

    @needs_ty
    @pytest.mark.parametrize("old, new, error", [
        ('        case "NetFail":\n            raise NotImplementedError("Net.NetFail")\n', "",
         "type-assertion-failure"),                       # a value left out of a mapping
        ('"saved": todo("read saved from the implementation")', '"saved": 0', "invalid-argument-type"),
        ('"ui": ui_of(todo("read ui from the implementation"))', '"ui": "Loading"', "invalid-argument-type"),
    ])
    def test_ty_finds_the_adapter_errors_adr_0011_names(self, settings_scaffold, tmp_path, old, new, error):
        text = settings_scaffold.read_text(encoding="utf-8")
        assert text.count(old) == 1
        broken = tmp_path / "adapter.py"
        broken.write_text(text.replace(old, new), encoding="utf-8")
        result = ty_check(broken)
        assert result.returncode == 1 and f"error[{error}]" in result.stdout, result.stdout

    def test_unfilled_scaffold_stops_conform_at_the_first_todo(self, settings_scaffold, capsys, unguarded):
        spec = settings_scaffold.parents[1] / "spec" / "Settings.qnt"
        code = main(unguarded(["conform", str(spec), "--adapter", shlex.join([sys.executable, str(settings_scaffold)]),
                               "--traces", "2", "--seed", "1", "--search-samples", "0"]))
        assert code == 2
        assert "NotImplementedError" in capsys.readouterr().err

    def test_filled_scaffold_conforms(self, settings_scaffold, tmp_path, capsys, unguarded):
        filled = tmp_path / "filled.py"
        filled.write_text(FILLED, encoding="utf-8")
        spec = settings_scaffold.parents[1] / "spec" / "Settings.qnt"
        cmd = shlex.join([sys.executable, str(filled), str(settings_scaffold)])
        code = main(unguarded(["conform", str(spec), "--adapter", cmd, "--traces", "5", "--seed", "1",
                               "--search-samples", "0"]))
        out = capsys.readouterr().out
        assert code == 0, out

    def test_a_state_the_spec_lacks_is_unmapped_and_a_mismatch(self, settings_scaffold, tmp_path, capsys, unguarded):
        filled = tmp_path / "filled.py"
        filled.write_text(FILLED, encoding="utf-8")
        spec = settings_scaffold.parents[1] / "spec" / "Settings.qnt"
        cmd = shlex.join([sys.executable, str(filled), str(settings_scaffold), "loading"])
        code = main(unguarded(["conform", str(spec), "--adapter", cmd, "--traces", "5", "--seed", "1",
                               "--search-samples", "0"]))
        out = capsys.readouterr().out
        assert code == 1 and "[mismatch]" in out and "'loading'" in out, out


@pytest.mark.quint
class TestShapes:
    @needs_ty
    def test_passes_ty_as_generated(self, shapes_scaffold):
        result = ty_check(shapes_scaffold)
        assert result.returncode == 0, result.stdout

    def test_types_follow_the_json_forms(self, shapes_scaffold):
        text = shapes_scaffold.read_text(encoding="utf-8")
        assert 'class Circle(TypedDict):\n    tag: Literal["Circle"]\n    value: int' in text
        assert 'Shape = Literal["Dot"] | Circle | Rect' in text
        assert 'Flags = TypedDict("Flags", {"from": bool, "n": int})' in text  # `from` is a Python keyword
        assert "colors: list[tuple[Color | Unmapped, int]]" in text
        assert "last: tuple[Color | Unmapped, TintObserved | Unmapped]" in text
        # Tint is received as is, and returned with room for an unmapped Color inside.
        assert "def do_paint(c: Color, t: Tint)" in text
        assert "class TintedObserved(TypedDict):\n    tag: Literal[\"Tinted\"]\n    value: Color | Unmapped" in text

    def test_reads_what_trs_sends_and_rejects_the_rest(self, shapes_scaffold):
        replies = exchange(
            shapes_scaffold,
            {"type": "step", "action": "add", "args": {"s": {"tag": "Rect", "value": {"w": 1, "h": 2}}}},
            {"type": "step", "action": "add", "args": {"s": {"tag": "Rect", "value": {"w": 1}}}},
            {"type": "step", "action": "paint", "args": {"c": "Red", "t": {"tag": "Tinted", "value": "Blue"}}},
            {"type": "case", "input": {"shape": "Dot", "tint": "Plain"}},
            {"type": "step", "action": "fly", "args": {}},
            {"type": "what"},
        )
        assert replies == [
            {"error": "NotImplementedError: step add"},  # parsed, then reached the TODO
            {"error": "ValueError: expected ShapeRect, got {'w': 1}"},
            {"error": "ValueError: expected Color, got 'Blue'"},
            {"error": "NotImplementedError: run i on the implementation"},
            {"error": "ValueError: unknown action 'fly' with args []"},
            {"error": "unknown message type 'what'"},
        ]


@pytest.mark.quint
def test_one_action_with_two_sets_of_args_is_told_apart_by_their_names(tmp_path):
    spec = tmp_path / "Shapes.qnt"
    spec.write_text(SHAPES, encoding="utf-8")
    mod = module_of(load_ir(spec), "Shapes")
    color = Sum((("Red", None), ("Green", None)))
    kinds = [StepKind("step", Record((("c", color),)), "paint", True),
             StepKind("step", Record((("n", Prim("int")),)), "add", True)]
    out = tmp_path / "adapter.py"
    out.write_text(render("Shapes.qnt", mod, kinds, "unseen"), encoding="utf-8")
    text = out.read_text(encoding="utf-8")
    assert "case \"step\" if sorted(args) == ['c']:" in text and "case \"step\" if sorted(args) == ['n']:" in text
    assert exchange(out, {"type": "step", "action": "step", "args": {"n": 3}},
                    {"type": "step", "action": "step", "args": {"c": "Red"}}) == [
        {"error": "NotImplementedError: step step"}, {"error": "NotImplementedError: step step"}]
    if TY is not None:
        result = ty_check(out)
        assert result.returncode == 0, result.stdout


@pytest.mark.quint
def test_stateless_spec_gets_case_and_no_step(tmp_path):
    spec = tmp_path / "Price.qnt"
    spec.write_text("""module Price {
  type Size = Small | Large
  type Item = { size: Size, tags: Set[str], qty: int }
  type Quote = Free | Cost(int)
  pure val ALL_INPUTS: Set[Item] = Set({ size: Small, tags: Set(), qty: 1 })
  pure def decide(i: Item): Quote = if (i.qty > 5) Cost(i.qty) else Free
  var n: int
  action init = n' = 0
  action step = n' = n
}
""", encoding="utf-8")
    out = tmp_path / "adapter.py"
    assert main(["adapter", "init", str(spec), "-o", str(out)]) == 0
    text = out.read_text(encoding="utf-8")
    assert "def case(i: Item) -> Quote | Unmapped:" in text
    assert "def step(" not in text and "class Observation" not in text
    assert exchange(out, {"type": "case", "input": {"size": "Small", "tags": ["a"], "qty": 1}},
                    {"type": "step", "action": "init", "args": {}}) == [
        {"error": "NotImplementedError: run i on the implementation"},
        {"error": "unknown message type 'step'"}]


@pytest.mark.quint
def test_init_does_not_overwrite_without_force(settings_spec, tmp_path, capsys):
    out = tmp_path / "adapter.py"
    out.write_text("mine\n", encoding="utf-8")
    assert main(["adapter", "init", str(settings_spec), "-o", str(out)]) == 2
    assert "pass --force" in capsys.readouterr().err
    assert out.read_text(encoding="utf-8") == "mine\n"
    assert main(["adapter", "init", str(settings_spec), "-o", str(out), "--force"]) == 0
    assert out.read_text(encoding="utf-8").startswith('"""trs adapter for Settings.qnt')


@pytest.mark.quint
def test_init_to_stdout(settings_spec, capsys):
    assert main(["adapter", "init", str(settings_spec), "-o", "-"]) == 0
    assert "def main() -> None:" in capsys.readouterr().out
