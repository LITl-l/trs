import sys
from pathlib import Path

from conftest import BWRAP, needs_bwrap
from trs.adapter import Adapter
from trs.sandbox import wrap

SNOOP = Path(__file__).parent / "adapters" / "snoop.py"


def test_wrap_hides_oracle_files_and_dirs(tmp_path):
    spec = tmp_path / "Spec.qnt"
    spec.write_text("module Spec {}\n")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "Lib.qnt").write_text("module Lib {}\n")
    (tmp_path / "old.itf.json").write_text("{}\n")
    (tmp_path / "notes.txt").write_text("keep\n")
    rec = tmp_path / "rec"
    argv = wrap("/bin/bwrap", ["python3", "a.py"], spec, hide_dirs=[rec])
    bound = {argv[i + 2] for i, a in enumerate(argv) if a == "--dev-bind" and argv[i + 1] == "/dev/null"}
    assert bound == {str(p.resolve()) for p in (spec, tmp_path / "sub" / "Lib.qnt", tmp_path / "old.itf.json")}
    assert argv[argv.index("--tmpfs") + 1] == str(rec.resolve())
    assert {"--unshare-pid", "--die-with-parent"} <= set(argv)
    assert argv[-3:] == ["--", "python3", "a.py"]


@needs_bwrap
def test_adapter_cannot_read_the_spec_or_hidden_dirs(tmp_path):
    spec = tmp_path / "Spec.qnt"
    spec.write_text("module Spec { val secret = 42 }\n")
    hidden = tmp_path / "traces"
    hidden.mkdir()
    (hidden / "t0.itf.json").write_text('{"states": []}\n')
    visible = tmp_path / "visible.txt"
    visible.write_text("12345")
    with Adapter(wrap(BWRAP, [sys.executable, str(SNOOP)], spec, hide_dirs=[hidden])) as ad:
        assert ad.case({"path": str(spec)}) == 0                      # /dev/null: empty
        assert ad.case({"path": str(hidden / "t0.itf.json")}) == "FileNotFoundError"
        assert ad.case({"path": str(visible)}) == 5                   # the rest stays readable


def test_wrap_skips_hidden_files_that_do_not_exist(tmp_path):
    spec = tmp_path / "Spec.qnt"
    spec.write_text("module Spec {}\n")
    argv = wrap("/bin/bwrap", ["a"], spec, hide_files=[tmp_path / "typo.itf.json"])
    assert str(tmp_path / "typo.itf.json") not in argv
