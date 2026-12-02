import pytest

from trs.matrix import build_matrix
from trs.quint.ir import load_ir, module_of

pytestmark = pytest.mark.quint


def matrix(spec, **kw):
    return build_matrix(module_of(load_ir(spec), "Settings"), **kw)


def test_rows_and_columns(settings_spec):
    m = matrix(settings_spec)
    rows = dict(m.rows)
    assert m.columns == ["in.net", "in.op", "in.role", "st.draft", "st.hadError", "st.op", "st.role", "st.saved", "st.ui"]
    assert rows["pre:BasicSaved"] == {"in.role", "in.net"}
    assert rows["post:BasicSaved"] == frozenset()
    assert rows["R01"] == {"in.role", "in.net"}
    assert rows["Witness_RetrySaved"] == {"st.hadError", "st.saved"}


def test_unreferenced_factor_and_state_are_warned(settings_spec):
    w = matrix(settings_spec).warnings
    assert any(x.startswith("factor op ") for x in w)
    assert any(x.startswith("state variable op ") for x in w)


def test_coverage_tag_silences_the_factor_warning(settings_spec, mutate):
    mutate(settings_spec, "/// @factor 操作 @status fixed @basis SRC-1 §3.1",
           "/// @factor 操作 @status fixed @basis SRC-1 §3.1 @coverage all")
    assert not any(x.startswith("factor op ") for x in matrix(settings_spec).warnings)


def test_wide_rows_are_warned(settings_spec):
    w = matrix(settings_spec, max_refs=1).warnings
    assert any(x.startswith("pre:BasicSaved references 2 columns") for x in w)


def test_render_is_tsv(settings_spec):
    lines = matrix(settings_spec).render().splitlines()
    assert lines[0].split("\t")[0] == "row"
    assert "pre:ViewerDenied\t.\t.\tX\t" in lines[3] + "\t"
