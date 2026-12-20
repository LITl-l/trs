import re
import shlex
import sys

import pytest

from conftest import needs_bwrap
from trs import __version__
from trs.cli import main


def test_version_flag_prints_version(capsys):
    try:
        main(["--version"])
    except SystemExit as e:
        assert e.code == 0
    assert capsys.readouterr().out.strip() == f"trs {__version__}"


@pytest.mark.quint
def test_check_clean_spec_exits_zero(settings_spec, capsys):
    assert main(["check", str(settings_spec), "--max-steps", "8"]) == 0
    assert capsys.readouterr().out.strip().endswith("0 finding(s)")


@pytest.mark.quint
def test_check_reports_findings_and_exits_one(settings_spec, mutate, capsys):
    mutate(settings_spec, "| ViewerDenied => Rejected", "| ViewerDenied => Saved")
    assert main(["check", str(settings_spec), "--no-verify"]) == 1
    assert "[rule] R01: R-01 does not hold" in capsys.readouterr().out


@pytest.mark.quint
def test_broken_spec_exits_two(tmp_path, capsys):
    bad = tmp_path / "Bad.qnt"
    bad.write_text("module Bad { val x = }\n", encoding="utf-8")
    assert main(["check", str(bad)]) == 2
    assert "trs:" in capsys.readouterr().err


@pytest.mark.quint
def test_matrix_prints_tsv(settings_spec, capsys):
    assert main(["matrix", str(settings_spec)]) == 0
    assert capsys.readouterr().out.startswith("row\tin.net\t")


def test_tool_errors_exit_two(tmp_path, monkeypatch, capsys):
    spec = tmp_path / "S.qnt"
    spec.write_text("module S {}\n", encoding="utf-8")

    def boom(_path):
        raise FileNotFoundError("quint")

    monkeypatch.setattr("trs.cli.load_ir", boom)
    assert main(["check", str(spec)]) == 2
    assert capsys.readouterr().err.startswith("trs: ")


@pytest.mark.quint
def test_matrix_without_input_type_exits_two(tmp_path, capsys):
    spec = tmp_path / "NoInput.qnt"
    spec.write_text("module NoInput {\n  var x: int\n  action init = x' = 0\n  action step = x' = x\n}\n", encoding="utf-8")
    assert main(["matrix", str(spec)]) == 2
    assert "Input" in capsys.readouterr().err


@pytest.mark.quint
def test_empty_rule_tag_exits_two(settings_spec, mutate, capsys):
    mutate(settings_spec, "@rule R-01 @ears ubiquitous", "@rule @ears ubiquitous")
    assert main(["check", str(settings_spec), "--no-verify"]) == 2
    assert "@rule" in capsys.readouterr().err


@pytest.mark.quint
def test_mistyped_main_exits_two(settings_spec, capsys):
    assert main(["check", "--main", "Typo", "--no-verify", str(settings_spec)]) == 2
    assert "Typo" in capsys.readouterr().err


def test_value_and_key_errors_exit_two(tmp_path, monkeypatch, capsys):
    spec = tmp_path / "S.qnt"
    spec.write_text("module S {}\n", encoding="utf-8")
    for exc in (ValueError("v"), KeyError("k")):
        def boom(_path, exc=exc):
            raise exc

        monkeypatch.setattr("trs.cli.load_ir", boom)
        assert main(["check", str(spec)]) == 2


@pytest.mark.quint
def test_conform_clean_adapter_exits_zero(settings_spec, settings_adapter, unguarded, capsys):
    cmd = shlex.join(settings_adapter())
    code = main(unguarded(["conform", str(settings_spec), "--adapter", cmd, "--seed", "7", "--traces", "5",
                           "--max-steps", "10"]))
    out = capsys.readouterr().out
    assert code == 0
    assert out.startswith("seed: 7\n")
    assert out.rstrip().endswith("0 finding(s)")
    assert re.search(r"^coverage: Witness_RetrySaved [1-9]\d*/6 traces$", out, re.M)  # 5 traces and the example


@pytest.mark.quint
@needs_bwrap
def test_conform_runs_the_adapter_in_bubblewrap_by_default(settings_spec, settings_adapter, capsys):
    code = main(["conform", str(settings_spec), "--adapter", shlex.join(settings_adapter()), "--seed", "7",
                 "--traces", "5", "--max-steps", "10"])
    assert code == 0
    assert "sandbox: bubblewrap" in capsys.readouterr().out


@pytest.mark.quint
def test_conform_without_bwrap_on_linux_exits_two(settings_spec, settings_adapter, monkeypatch, capsys):
    monkeypatch.setattr("trs.cli.sys.platform", "linux")
    monkeypatch.setattr("trs.cli.shutil.which", lambda name: None)
    code = main(["conform", str(settings_spec), "--adapter", shlex.join(settings_adapter()), "--seed", "1"])
    assert code == 2
    assert "--no-sandbox" in capsys.readouterr().err


@pytest.mark.quint
def test_conform_with_bwrap_that_cannot_start_exits_two(settings_spec, settings_adapter, monkeypatch, capsys):
    monkeypatch.setattr("trs.cli.sys.platform", "linux")
    monkeypatch.setattr("trs.cli.shutil.which", lambda name: "/bin/bwrap")
    monkeypatch.setattr("trs.cli.usable", lambda bwrap: False)
    code = main(["conform", str(settings_spec), "--adapter", shlex.join(settings_adapter()), "--seed", "1"])
    assert code == 2
    assert "--no-sandbox" in capsys.readouterr().err


@pytest.mark.quint
def test_conform_says_when_the_sandbox_is_off(settings_spec, settings_adapter, monkeypatch, capsys):
    monkeypatch.setattr("trs.cli.sys.platform", "darwin")
    code = main(["conform", str(settings_spec), "--adapter", shlex.join(settings_adapter()),
                 "--seed", "7", "--traces", "5", "--max-steps", "10"])
    assert code == 0
    assert "sandbox: off (bubblewrap is Linux-only)" in capsys.readouterr().out
    code = main(["conform", str(settings_spec), "--adapter", shlex.join(settings_adapter()),
                 "--seed", "7", "--traces", "2", "--max-steps", "4", "--no-sandbox"])
    assert "sandbox: off (--no-sandbox)" in capsys.readouterr().out


@pytest.mark.quint
def test_conform_records_a_counterexample_that_replays(settings_spec, settings_adapter, unguarded, tmp_path, capsys):
    cmd = shlex.join(settings_adapter("drop-draft"))
    code = main(unguarded(["conform", str(settings_spec), "--adapter", cmd, "--seed", "7",
                           "--traces", "30", "--max-steps", "12", "--record", str(tmp_path / "rec")]))
    out = capsys.readouterr().out
    assert code == 1
    assert "[mismatch]" in out and "(shrunk from" in out
    records = sorted((tmp_path / "rec").glob("mismatch-*.itf.json"))
    assert records
    assert main(unguarded(["replay", str(settings_spec), str(records[0]), "--adapter", cmd])) == 1
    clean = shlex.join(settings_adapter())
    assert main(unguarded(["replay", str(settings_spec), str(records[0]), "--adapter", clean])) == 0


@pytest.mark.quint
def test_replay_with_a_mistyped_trace_exits_two_and_creates_nothing(settings_spec, settings_adapter, tmp_path, capsys):
    typo = tmp_path / "typo.itf.json"
    code = main(["replay", str(settings_spec), str(typo), "--adapter", shlex.join(settings_adapter())])
    assert code == 2
    assert not typo.exists()


@pytest.mark.quint
def test_conform_with_record_containing_the_cwd_exits_two(settings_spec, settings_adapter, tmp_path, monkeypatch, capsys):
    inner = tmp_path / "work"
    inner.mkdir()
    monkeypatch.chdir(inner)
    code = main(["conform", str(settings_spec), "--adapter", shlex.join(settings_adapter()), "--seed", "1",
                 "--no-sandbox", "--record", str(tmp_path)])
    assert code == 2
    assert "--record must not contain the working directory" in capsys.readouterr().err


@pytest.mark.quint
def test_conform_with_unstartable_adapter_exits_two(settings_spec, unguarded, capsys):
    code = main(unguarded(["conform", str(settings_spec), "--adapter", "/nonexistent/trs-adapter", "--seed", "1"]))
    assert code == 2
    assert "cannot start adapter" in capsys.readouterr().err


@pytest.mark.quint
def test_conform_with_an_observation_of_the_wrong_shape_exits_two(settings_spec, settings_adapter, unguarded, capsys):
    cmd = shlex.join(settings_adapter("int-bools"))
    code = main(unguarded(["conform", str(settings_spec), "--adapter", cmd, "--seed", "7", "--traces", "3"]))
    assert code == 2
    assert "observation.saved: expected bool, got 0" in capsys.readouterr().err


@pytest.mark.quint
def test_conform_with_empty_adapter_exits_two(settings_spec, capsys):
    assert main(["conform", str(settings_spec), "--adapter", "", "--seed", "1"]) == 2
    assert "empty adapter command" in capsys.readouterr().err


@pytest.mark.quint
def test_conform_reports_nondeterminism_and_exits_one(settings_spec, settings_adapter, unguarded, capsys):
    cmd = shlex.join(settings_adapter("flaky"))
    code = main(unguarded(["conform", str(settings_spec), "--adapter", cmd, "--seed", "7", "--traces", "3",
                           "--max-steps", "4"]))
    assert code == 1
    assert "[nondeterministic]" in capsys.readouterr().out


@pytest.mark.quint
def test_conform_reports_an_unexercised_witness_and_exits_one(settings_spec, settings_adapter, unguarded, capsys,
                                                              drop_examples):
    drop_examples(settings_spec)
    cmd = shlex.join(settings_adapter())
    code = main(unguarded(["conform", str(settings_spec), "--adapter", cmd, "--seed", "7", "--traces", "3",
                           "--max-steps", "4"]))
    out = capsys.readouterr().out
    assert code == 1
    assert "coverage: Witness_RetrySaved 0/3 traces" in out
    assert "search: Witness_RetrySaved not reached in 10000 model samples" in out
    assert "[unexercised] Witness_RetrySaved" in out


@pytest.mark.quint
def test_conform_searches_for_the_witness_the_traces_missed(settings_spec, settings_adapter, unguarded, capsys,
                                                            drop_examples):
    drop_examples(settings_spec)
    cmd = shlex.join(settings_adapter())
    code = main(unguarded(["conform", str(settings_spec), "--adapter", cmd, "--seed", "7", "--traces", "3",
                           "--max-steps", "10"]))
    out = capsys.readouterr().out
    assert code == 0
    assert "coverage: Witness_RetrySaved 0/3 traces" in out
    assert re.search(r"^search: Witness_RetrySaved reached by a \d+-step trace, "
                     r"compared as search-Witness_RetrySaved\.itf\.json$", out, re.M)


@pytest.mark.quint
def test_conform_without_search_reports_the_witness_unexercised(settings_spec, settings_adapter, unguarded, capsys,
                                                                drop_examples):
    drop_examples(settings_spec)
    cmd = shlex.join(settings_adapter())
    code = main(unguarded(["conform", str(settings_spec), "--adapter", cmd, "--seed", "7", "--traces", "3",
                           "--max-steps", "10", "--search-samples", "0"]))
    out = capsys.readouterr().out
    assert code == 1
    assert "search:" not in out
    assert "[unexercised] Witness_RetrySaved" in out and "raise --traces or --max-steps" in out


@pytest.mark.quint
def test_adapter_timeout_bounds_the_wait_for_a_reply(settings_spec, capsys):
    silent = f"{shlex.quote(sys.executable)} -c 'import time; time.sleep(30)'"
    assert main(["conform", str(settings_spec), "--adapter", silent, "--no-sandbox", "--adapter-timeout", "0.5"]) == 2
    assert "adapter did not answer within 0.5s" in capsys.readouterr().err
