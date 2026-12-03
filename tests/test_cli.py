import pytest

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
