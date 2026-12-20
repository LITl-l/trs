import os
import shutil
import sys
from collections.abc import Callable
from pathlib import Path

import pytest
from hypothesis import settings

from trs.sandbox import usable

# ADR 0012: the same examples on every run (PRs, the Nix build, local runs), so a failure is the change's; the
# nightly run draws new ones. A failure prints @reproduce_failure to replay it locally.
settings.register_profile("pr", derandomize=True, database=None, deadline=None, max_examples=200, print_blob=True)
settings.register_profile("nightly", database=None, deadline=None, max_examples=5000, print_blob=True)
settings.load_profile(os.environ.get("HYPOTHESIS_PROFILE", "pr"))

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def settings_spec(tmp_path: Path) -> Path:
    """A private copy of the PBI-123 fixture; the file stem must stay `Settings` (= module name)."""
    dst = tmp_path / "Settings.qnt"
    dst.write_text((FIXTURES / "Settings.qnt").read_text(encoding="utf-8"), encoding="utf-8")
    return dst


@pytest.fixture
def mutate() -> Callable[[Path, str, str], Path]:
    def _mutate(spec: Path, old: str, new: str) -> Path:
        text = spec.read_text(encoding="utf-8")
        assert text.count(old) == 1, f"mutation anchor must occur exactly once: {old!r}"
        spec.write_text(text.replace(old, new), encoding="utf-8")
        return spec

    return _mutate


@pytest.fixture
def drop_examples() -> Callable[[Path], Path]:
    """Remove the fixture's `run Example_*` / `run Twin_*` block: for tests about what the generated traces alone
    reach (an example reaches Witness_RetrySaved every time)."""
    def _drop(spec: Path) -> Path:
        text = spec.read_text(encoding="utf-8")
        start = text.index("  // ---------- 具体例")
        spec.write_text(text[:start].rstrip() + "\n}\n", encoding="utf-8")
        return spec

    return _drop


ADAPTERS = Path(__file__).parent / "adapters"


@pytest.fixture
def settings_adapter() -> Callable[..., list[str]]:
    """Command line of the reference adapter, with optional bugs (`drop-draft`, `viewer-saves`, `int-bools`, `flaky`, `leaky`,
    `retry-loses-save`,
    `missing-draft`, `loading`, `case-int`, `case-pending`)."""
    def _cmd(*bugs: str) -> list[str]:
        return [sys.executable, str(ADAPTERS / "settings.py"), *bugs]

    return _cmd


BWRAP = shutil.which("bwrap") or ""  # "" when absent: BWRAP_OK is then False and the tests skip
BWRAP_OK = bool(BWRAP and usable(BWRAP))
needs_bwrap = pytest.mark.skipif(not BWRAP_OK, reason="bubblewrap cannot start here")


@pytest.fixture
def unguarded() -> Callable[[list[str]], list[str]]:
    """Append `--no-sandbox` to conform/replay argv where bubblewrap cannot start (the Nix build sandbox, CI containers)."""
    def _argv(argv: list[str]) -> list[str]:
        return argv if BWRAP_OK else [*argv, "--no-sandbox"]

    return _argv
