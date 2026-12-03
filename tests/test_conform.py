import pytest

from trs.adapter import Adapter
from trs.conform import has_stateless, stateless_findings
from trs.quint.ir import load_ir, module_of

pytestmark = pytest.mark.quint


@pytest.fixture
def mod(settings_spec):
    return module_of(load_ir(settings_spec), "Settings")


def test_fixture_has_a_stateless_oracle(mod):
    assert has_stateless(mod)


def test_correct_adapter_matches_every_input(settings_spec, mod, settings_adapter):
    with Adapter(settings_adapter()) as ad:
        assert stateless_findings(settings_spec, mod, ad) == []


def test_wrong_decision_is_reported_for_each_affected_input(settings_spec, mod, settings_adapter):
    with Adapter(settings_adapter("viewer-saves")) as ad:
        found = stateless_findings(settings_spec, mod, ad)
    assert len(found) == 6  # Viewer x 3 ops x 2 nets
    assert all(f.kind == "mismatch" and '"role": "Viewer"' in f.subject for f in found)
    assert {f.detail for f in found} == {'oracle "Rejected" != observed "Saved"'}
