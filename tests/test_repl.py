import pytest

from trs.errors import QuintError
from trs.quint.repl import evaluate
from trs.quint.values import QSet, parse

pytestmark = pytest.mark.quint


def test_evaluates_in_order(settings_spec):
    assert evaluate(settings_spec, "Settings", ["Gaps", "1 + 2"]) == ["Set()", "3"]


def test_multiline_results_are_kept_whole(settings_spec):
    [text] = evaluate(settings_spec, "Settings", ["ALL_INPUTS.filter(i => i.role == Viewer and i.op == Add)"])
    value = parse(text)
    assert isinstance(value, QSet) and len(value.items) == 2


def test_error_names_the_expression(settings_spec):
    with pytest.raises(QuintError, match="nosuchname"):
        evaluate(settings_spec, "Settings", ["1", "nosuchname"])
