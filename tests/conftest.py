from collections.abc import Callable
from pathlib import Path

import pytest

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
