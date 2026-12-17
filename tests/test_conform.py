from typing import cast

import pytest

from trs.adapter import Adapter, AdapterError
from trs.conform import (Unreproducible, check_trace, has_stateful, has_stateless, search_unreached,
                        stateful_findings, stateless_findings)
from trs.errors import QuintError
from trs.quint.ir import load_ir, module_of
from trs.quint.itf import Step, generate_traces, load_steps, search_trace
from trs.jsondata import obj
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
        r = stateful_findings(settings_spec, mod, ad, traces)
    assert r.counterexamples == [] and r.unstable == []


def test_lost_draft_shrinks_to_the_double_failure(settings_spec, mod, settings_adapter, tmp_path):
    traces = generate_traces(settings_spec, "Settings", 30, 12, 7, tmp_path)
    with Adapter(settings_adapter("drop-draft")) as ad:
        r = stateful_findings(settings_spec, mod, ad, traces)
    found, unstable = r.counterexamples, r.unstable
    assert unstable == []
    assert found, "seed 7 must produce a trace with two failed saves"
    cx = found[0]
    assert [s.action for s in cx.steps] == ["init", "edit", "save", "respond", "retry", "respond"]
    assert [cx.steps[3].picks["n"], cx.steps[5].picks["n"]] == [Variant("NetFail"), Variant("NetFail")]
    assert cx.model[-1]["draft"] == Variant("Edited")
    assert obj(cx.observed[-1])["draft"] == "Empty"
    f = cx.finding()
    assert f.kind == "mismatch" and "step 6 respond" in f.subject and "shrunk from" in f.detail


def test_integer_is_not_a_boolean(settings_spec, mod, settings_adapter, tmp_path):
    # saved: 0 must not pass for saved: false, and it is the adapter's error, not a mismatch (ADR 0011).
    traces = generate_traces(settings_spec, "Settings", 30, 12, 7, tmp_path)
    with Adapter(settings_adapter("int-bools")) as ad, pytest.raises(AdapterError) as e:
        stateful_findings(settings_spec, mod, ad, traces)
    assert str(e.value).startswith("t0 step 1 init: observation.saved: expected bool, got 0")


def test_missing_observed_field_is_the_adapters_error(settings_spec, mod, settings_adapter, tmp_path):
    traces = generate_traces(settings_spec, "Settings", 3, 10, 7, tmp_path)
    with Adapter(settings_adapter("missing-draft")) as ad, pytest.raises(AdapterError, match="missing draft"):
        stateful_findings(settings_spec, mod, ad, traces)


def test_state_the_model_lacks_is_a_mismatch_that_says_so(settings_spec, mod, settings_adapter, tmp_path):
    traces = generate_traces(settings_spec, "Settings", 3, 10, 7, tmp_path)
    with Adapter(settings_adapter("loading")) as ad:
        r = stateful_findings(settings_spec, mod, ad, traces)
    assert r.counterexamples
    for cx in r.counterexamples:  # one per trace: they differ in init's picks
        assert [s.action for s in cx.steps] == ["init", "edit", "save"]
        assert cx.unknown == ['observation.ui = "Loading" is not one of Editing | Saving | ErrorShown | Done | Denied']
        assert "the implementation reached a state the model lacks" in cx.finding().detail


def test_case_answer_of_the_wrong_shape_is_the_adapters_error(settings_spec, mod, settings_adapter):
    with Adapter(settings_adapter("case-int")) as ad, pytest.raises(AdapterError, match="expected Saved"):
        stateless_findings(settings_spec, mod, ad)


def test_case_answer_the_model_lacks_is_a_mismatch(settings_spec, mod, settings_adapter):
    with Adapter(settings_adapter("case-pending")) as ad:
        found = stateless_findings(settings_spec, mod, ad)
    assert found and {f.kind for f in found} == {"mismatch"}
    assert all('observation = "Pending" is not one of' in f.detail for f in found)


def test_order_dependent_answers_are_nondeterministic(settings_spec, mod, settings_adapter):
    with Adapter(settings_adapter("flaky")) as ad:
        found = stateless_findings(settings_spec, mod, ad)
    assert found and {f.kind for f in found} == {"nondeterministic"}
    assert all('"role": "Viewer"' in f.subject for f in found)


def test_state_leaking_across_reset_is_nondeterministic(settings_spec, mod, settings_adapter, tmp_path):
    traces = generate_traces(settings_spec, "Settings", 30, 12, 7, tmp_path)
    with Adapter(settings_adapter("leaky")) as ad:
        unstable = stateful_findings(settings_spec, mod, ad, traces).unstable
    assert unstable and {f.kind for f in unstable} == {"nondeterministic"}


def test_shrink_that_stops_reproducing_is_nondeterminism(settings_spec, mod, monkeypatch, tmp_path):
    calls = []

    def compare(spec, mod, adapter, name, steps, quint, probes=()):  # mismatches once, then never again
        calls.append(len(steps))
        return (len(steps) - 1 if len(calls) == 1 else None), None, []

    trace = tmp_path / "t0.itf.json"
    monkeypatch.setattr("trs.conform._compare", compare)
    monkeypatch.setattr("trs.conform._nondeterminism", lambda *a: None)
    steps = [Step("init")] * 3
    no_adapter = cast(Adapter, None)  # never used: _compare and _nondeterminism are patched
    monkeypatch.setattr("trs.conform.load_steps", lambda p: steps)
    r = stateful_findings(settings_spec, mod, no_adapter, [trace])
    cxs, unstable = r.counterexamples, r.unstable
    assert r.checked == 0  # a trace that did not reproduce counts as not compared
    assert cxs == []
    assert [(f.kind, f.subject) for f in unstable] == [("nondeterministic", "t0")]
    with pytest.raises(Unreproducible):
        calls.clear()
        check_trace(settings_spec, mod, no_adapter, "t0", steps)


def test_witnesses_are_counted_per_trace(settings_spec, mod, settings_adapter, tmp_path):
    traces = generate_traces(settings_spec, "Settings", 30, 12, 7, tmp_path)
    with Adapter(settings_adapter()) as ad:
        r = stateful_findings(settings_spec, mod, ad, traces)
    assert r.checked == 30
    assert 0 < r.reached["Witness_RetrySaved"] <= 30
    assert r.unexercised() == []


def test_witness_deeper_than_the_traces_is_unexercised(settings_spec, mod, settings_adapter, tmp_path):
    # Witness_RetrySaved needs init + edit, save, respond, retry, respond: 4 steps after init cannot reach it.
    traces = generate_traces(settings_spec, "Settings", 10, 4, 7, tmp_path)
    with Adapter(settings_adapter()) as ad:
        r = stateful_findings(settings_spec, mod, ad, traces)
    assert r.counterexamples == [] and r.unstable == []
    assert r.reached == {"Witness_RetrySaved": 0}
    [f] = r.unexercised()
    assert (f.kind, f.subject) == ("unexercised", "Witness_RetrySaved")
    assert "10 traces" in f.detail


def test_search_finds_a_trace_that_reaches_the_witness(settings_spec, tmp_path):
    out = search_trace(settings_spec, "Settings", "Witness_RetrySaved", 10000, 10, 7, tmp_path / "s.itf.json")
    assert out is not None and out == tmp_path / "s.itf.json"
    steps = load_steps(out)
    assert steps[0].action == "init" and steps[-1].action == "respond"
    assert {"save", "retry"} <= {s.action for s in steps}


def test_failed_search_leaves_no_trace(settings_spec, tmp_path):
    # 4 steps after init cannot reach Witness_RetrySaved, and Quint writes a trace anyway.
    assert search_trace(settings_spec, "Settings", "Witness_RetrySaved", 200, 4, 7, tmp_path / "s.itf.json") is None
    assert not (tmp_path / "s.itf.json").exists()


def test_search_for_an_unknown_name_is_a_quint_error(settings_spec, tmp_path):
    with pytest.raises(QuintError):
        search_trace(settings_spec, "Settings", "Witness_Nope", 10, 4, 7, tmp_path / "s.itf.json")


def test_search_compares_a_trace_to_the_witness_the_traces_missed(settings_spec, mod, settings_adapter, tmp_path):
    # Seed 7: none of 3 random traces of 10 steps takes the retry path.
    traces = generate_traces(settings_spec, "Settings", 3, 10, 7, tmp_path / "random")
    with Adapter(settings_adapter()) as ad:
        r = stateful_findings(settings_spec, mod, ad, traces)
        assert r.reached == {"Witness_RetrySaved": 0}
        search_unreached(settings_spec, mod, ad, r, 10000, 10, 7, tmp_path / "search")
    assert r.reached == {"Witness_RetrySaved": 1} and r.checked == 4
    assert r.found == {"Witness_RetrySaved": tmp_path / "search" / "search-Witness_RetrySaved.itf.json"}
    assert r.unexercised() == [] and r.counterexamples == [] and r.unstable == []


def test_searched_trace_finds_a_bug_the_random_traces_missed(settings_spec, mod, settings_adapter, tmp_path):
    # The adapter forgets the error state on the retry path only; no random trace takes it.
    traces = generate_traces(settings_spec, "Settings", 3, 10, 7, tmp_path / "random")
    with Adapter([*settings_adapter(), "retry-loses-save"]) as ad:
        r = stateful_findings(settings_spec, mod, ad, traces)
        assert r.counterexamples == []
        search_unreached(settings_spec, mod, ad, r, 10000, 10, 7, tmp_path / "search")
    [cx] = r.counterexamples
    assert cx.trace == "search-Witness_RetrySaved" and cx.steps[-1].action == "respond"


def test_witness_the_search_cannot_reach_stays_unexercised(settings_spec, mod, settings_adapter, tmp_path):
    traces = generate_traces(settings_spec, "Settings", 3, 4, 7, tmp_path / "random")
    with Adapter(settings_adapter()) as ad:
        r = search_unreached(settings_spec, mod, ad, stateful_findings(settings_spec, mod, ad, traces),
                             200, 4, 7, tmp_path / "search")
    assert r.found == {} and r.uncompared == {}
    [f] = r.unexercised()
    assert "200 model samples found no trace" in f.detail and "--search-samples" in f.detail


def test_searched_trace_that_does_not_replay_alike_is_not_counted(settings_spec, mod, settings_adapter, tmp_path):
    # `leaky` keeps the failure count across reset: the second replay of a trace with a failure differs.
    traces = generate_traces(settings_spec, "Settings", 3, 10, 7, tmp_path / "random")
    with Adapter(settings_adapter()) as ad:
        r = stateful_findings(settings_spec, mod, ad, traces)
    with Adapter(settings_adapter("leaky")) as ad:
        search_unreached(settings_spec, mod, ad, r, 10000, 10, 7, tmp_path / "search")
    assert r.reached == {"Witness_RetrySaved": 0}
    assert r.uncompared == {"Witness_RetrySaved": tmp_path / "search" / "search-Witness_RetrySaved.itf.json"}
    assert [f.kind for f in r.unstable] == ["nondeterministic"]
    [f] = r.unexercised()
    assert "search-Witness_RetrySaved.itf.json" in f.detail and "fix the adapter" in f.detail
