import pytest

from trs.quint.ir import constructor_types, docs, input_factors, load_ir, match_branches, module_of, refs

pytestmark = pytest.mark.quint


@pytest.fixture
def mod(settings_spec):
    return module_of(load_ir(settings_spec), "Settings")


def test_module_view(mod):
    assert mod.name == "Settings"
    assert mod.doc.startswith("PBI-123")
    assert set(mod.vars) == {"role", "op", "ui", "draft", "saved", "hadError"}
    assert {"pre", "post", "acId", "R01", "Inv_KeepDraftOnError", "Witness_RetrySaved"} <= set(mod.defs)


def test_constructor_docs_are_reattached_to_their_type(mod):
    assert constructor_types(mod)["Viewer"] == "Role"
    assert docs(mod)["Role"].startswith("@factor 権限")


def test_input_factors_map_fields_to_types(mod):
    assert input_factors(mod) == {"role": "Role", "op": "Op", "net": "Net"}


def test_refs_follow_calls(mod):
    assert refs(mod, mod.defs["Inv_KeepDraftOnError"]) == {"st.ui", "st.draft"}
    # R01 reaches the factors only through decide -> pre/post
    assert refs(mod, mod.defs["R01"]) == {"in.role", "in.net"}


def test_match_branches_of_pre(mod):
    branches = dict(match_branches(mod.defs["pre"]))
    assert set(branches) == {"BasicSaved", "NetFailKept", "ViewerDenied"}
    assert refs(mod, branches["ViewerDenied"]) == {"in.role"}
