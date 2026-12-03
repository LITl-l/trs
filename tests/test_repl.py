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


def test_output_beyond_the_pipe_buffer_is_not_truncated(settings_spec):
    results = evaluate(settings_spec, "Settings", ["1.to(30000)", "1 + 1"])
    assert len(results[0]) > 64 * 1024
    assert results[1] == "2"
