import pytest

from trs.adapter import Adapter
from trs.conform import (Unreproducible, check_trace, has_stateful, has_stateless, stateful_findings,
                        stateless_findings)
from trs.quint.ir import load_ir, module_of
from trs.quint.itf import generate_traces
from trs.quint.values import Variant, to_json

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


def test_fixture_has_observed_state(mod):
    assert has_stateful(mod)


def test_correct_adapter_follows_every_trace(settings_spec, mod, settings_adapter, tmp_path):
    traces = generate_traces(settings_spec, "Settings", 10, 10, 7, tmp_path)
    with Adapter(settings_adapter()) as ad:
        cxs, unstable = stateful_findings(settings_spec, mod, ad, traces)
    assert cxs == [] and unstable == []


def test_lost_draft_shrinks_to_the_double_failure(settings_spec, mod, settings_adapter, tmp_path):
    traces = generate_traces(settings_spec, "Settings", 30, 12, 7, tmp_path)
    with Adapter(settings_adapter("drop-draft")) as ad:
        found, unstable = stateful_findings(settings_spec, mod, ad, traces)
    assert unstable == []
    assert found, "seed 7 must produce a trace with two failed saves"
    cx = found[0]
    assert [s.action for s in cx.steps] == ["init", "edit", "save", "respond", "retry", "respond"]
    assert [cx.steps[3].picks["n"], cx.steps[5].picks["n"]] == [Variant("NetFail"), Variant("NetFail")]
    assert to_json(cx.model[-1])["draft"] == "Edited"
    assert cx.observed[-1]["draft"] == "Empty"
    f = cx.finding()
    assert f.kind == "mismatch" and "step 6 respond" in f.subject and "shrunk from" in f.detail


def test_integer_is_not_a_boolean(settings_spec, mod, settings_adapter, tmp_path):
    traces = generate_traces(settings_spec, "Settings", 30, 12, 7, tmp_path)
    with Adapter(settings_adapter("int-bools")) as ad:
        found, unstable = stateful_findings(settings_spec, mod, ad, traces)
    assert unstable == []
    assert found, "saved: 0 must not pass for saved: false"
    assert "false" in found[0].finding().detail


def test_order_dependent_answers_are_nondeterministic(settings_spec, mod, settings_adapter):
    with Adapter(settings_adapter("flaky")) as ad:
        found = stateless_findings(settings_spec, mod, ad)
    assert found and {f.kind for f in found} == {"nondeterministic"}
    assert all('"role": "Viewer"' in f.subject for f in found)


def test_state_leaking_across_reset_is_nondeterministic(settings_spec, mod, settings_adapter, tmp_path):
    traces = generate_traces(settings_spec, "Settings", 30, 12, 7, tmp_path)
    with Adapter(settings_adapter("leaky")) as ad:
        _, unstable = stateful_findings(settings_spec, mod, ad, traces)
    assert unstable and {f.kind for f in unstable} == {"nondeterministic"}


def test_shrink_that_stops_reproducing_is_nondeterminism(settings_spec, mod, monkeypatch, tmp_path):
    calls = []

    def compare(spec, mod, adapter, steps, quint):  # mismatches once, then never again
        calls.append(len(steps))
        return (len(steps) - 1 if len(calls) == 1 else None), None, []

    trace = tmp_path / "t0.itf.json"
    monkeypatch.setattr("trs.conform._compare", compare)
    monkeypatch.setattr("trs.conform._nondeterminism", lambda *a: None)
    monkeypatch.setattr("trs.conform.load_steps", lambda p: [object()] * 3)
    cxs, unstable = stateful_findings(settings_spec, mod, None, [trace])
    assert cxs == []
    assert [(f.kind, f.subject) for f in unstable] == [("nondeterministic", "t0")]
    with pytest.raises(Unreproducible):
        calls.clear()
        check_trace(settings_spec, mod, None, "t0", [object()] * 3)
