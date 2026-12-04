import pytest

from trs.errors import QuintError
from trs.model import observed_vars, resolve, run_model, witnesses
from trs.quint.ir import load_ir, module_of
from trs.quint.itf import Step, generate_traces, load_steps
from trs.quint.values import Variant, to_json

pytestmark = pytest.mark.quint

INIT = Step("init", {"r": Variant("Admin"), "o": Variant("Change")})


@pytest.fixture
def mod(settings_spec):
    return module_of(load_ir(settings_spec), "Settings")


def test_observed_vars_are_the_tagged_ones(mod):
    assert observed_vars(mod) == ["draft", "saved", "ui"]


def test_resolve_maps_steps_to_calls(mod):
    assert resolve(mod, INIT) == "initWith(Admin, Change)"
    assert resolve(mod, Step("respond", {"n": Variant("NetFail")})) == "respond(NetFail)"
    assert resolve(mod, Step("edit")) == "edit"
    with pytest.raises(QuintError, match="cannot replay"):
        resolve(mod, Step("edit", {"zzz": 1}))


def test_run_model_projects_after_every_step(settings_spec, mod):
    run = run_model(settings_spec, mod, [INIT, Step("edit"), Step("save"), Step("respond", {"n": Variant("NetFail")})])
    assert run.invalid_at is None
    assert [to_json(s)["ui"] for s in run.states] == ["Editing", "Editing", "Saving", "ErrorShown"]
    assert to_json(run.states[-1]) == {"draft": "Edited", "saved": False, "ui": "ErrorShown"}


def test_run_model_stops_at_a_rejected_step(settings_spec, mod):
    run = run_model(settings_spec, mod, [INIT, Step("save")])  # save needs an edited draft
    assert run.invalid_at == 1
    assert len(run.states) == 1


def test_generated_traces_are_reproducible_and_replayable(settings_spec, mod, tmp_path):
    a = generate_traces(settings_spec, "Settings", 5, 8, 7, tmp_path / "a")
    b = generate_traces(settings_spec, "Settings", 5, 8, 7, tmp_path / "b")
    assert len(a) == 5
    assert [load_steps(p) for p in a] == [load_steps(p) for p in b]
    steps = load_steps(a[0])
    assert steps[0].action == "init"
    assert run_model(settings_spec, mod, steps).invalid_at is None


def test_run_model_evaluates_probes_after_every_step(settings_spec, mod):
    steps = [INIT, Step("edit"), Step("save"), Step("respond", {"n": Variant("NetFail")}), Step("retry"),
             Step("respond", {"n": Variant("NetOk")})]
    run = run_model(settings_spec, mod, steps, probes=["Witness_RetrySaved"])
    assert [p["Witness_RetrySaved"] for p in run.probes] == [False] * 5 + [True]


def test_witnesses_are_the_witness_definitions(mod):
    assert witnesses(mod) == ["Witness_RetrySaved"]
