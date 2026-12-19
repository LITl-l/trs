"""`trs adapter describe`: the adapter protocol of one spec, as JSON Schema 2020-12 (ADR 0011)."""

import tempfile
from dataclasses import dataclass
from pathlib import Path

from trs.adapter import PROTOCOL_VERSION
from trs.conform import has_stateful, has_stateless
from trs.errors import QuintError
from trs.jsondata import Json, JsonObject
from trs.model import actions, target
from trs.protocol import Record, args_type, decide_type, input_type, json_schema, observation_type
from trs.quint.ir import Module
from trs.quint.itf import generate_traces, load_steps


def _message(kind: str, fields: JsonObject, description: str | None = None) -> JsonObject:
    props: JsonObject = {"type": {"const": kind}} | fields
    schema: JsonObject = {"type": "object", "properties": props, "required": list(props),
                          "additionalProperties": False}
    return schema | ({"description": description} if description else {})


def _reply(observation: JsonObject, description: str) -> JsonObject:
    return {"type": "object", "properties": {"observation": observation}, "required": ["observation"],
            "description": description}


@dataclass(frozen=True)
class StepKind:
    """One kind of `step` request: an action name as Quint records it, with the names of its args."""
    action: str           # what the adapter receives
    args: Record          # the parameters of `replayed`, with their types
    replayed: str         # the model's action that replays it
    seen: bool            # False: no generated trace had it (an action with parameters, listed so as not to miss it)


def step_kinds(spec: Path, mod: Module, traces: int, max_steps: int, seed: int, quint: str) -> list[StepKind]:
    """What the generated traces send as (action name, arg names), then the unseen actions with arguments.

    Collected from traces, not read from the IR: which name Quint records depends on how the spec is written
    (ADR 0010)."""
    seen: dict[tuple[str, tuple[str, ...]], str] = {}  # what Quint records -> the action that replays it
    with tempfile.TemporaryDirectory(prefix="trs-") as tmp:
        for path in generate_traces(spec, mod.name, traces, max_steps, seed, Path(tmp), quint):
            for step in load_steps(path):
                key = (step.action, tuple(sorted(step.picks)))
                if key not in seen:
                    try:
                        seen[key] = target(mod, step)
                    except QuintError as e:  # conform could not replay it either
                        raise QuintError(f"{e} (`trs check` reports this as unreplayable)") from None
    kinds = [StepKind(action, args_type(mod, replayed), replayed, True)
             for (action, _), replayed in sorted(seen.items())]
    replayed_by = set(seen.values())
    kinds += [StepKind(name, args_type(mod, name), name, False)
              for name, params in sorted(actions(mod).items()) if params and name not in replayed_by]
    return kinds


def unseen_note(traces: int, max_steps: int, seed: int) -> str:
    return (f"not seen in the generated traces ({traces} traces, seed {seed}, up to {max_steps} steps): "
            "Quint may record this step under another action name")


def _steps(spec: Path, mod: Module, traces: int, max_steps: int, seed: int, quint: str) -> list[JsonObject]:
    """One schema per kind of step request."""
    schemas: list[JsonObject] = []
    for k in step_kinds(spec, mod, traces, max_steps, seed, quint):
        note = (unseen_note(traces, max_steps, seed) if not k.seen
                else None if k.action == k.replayed else f"the model replays this step with {k.replayed}")
        schemas.append(_message("step", {"action": {"const": k.action}, "args": json_schema(k.args)}, note))
    return schemas


def describe(spec: Path, mod: Module, traces: int = 20, max_steps: int = 10, seed: int = 0,
             quint: str = "quint") -> JsonObject:
    stateless, stateful = has_stateless(mod), has_stateful(mod)
    if not (stateless or stateful):
        raise QuintError("nothing to describe: define decide and ALL_INPUTS, or tag state variables with @observe")
    defs: JsonObject = {
        "reset": _message("reset", {}),
        "resetReply": {"type": "object", "description": "any object, e.g. {}"},
        "errorReply": {"type": "object", "properties": {"error": {}}, "required": ["error"],
                       "description": "any request may be answered with this: trs stops with exit code 2"},
    }
    requests: list[Json] = [{"$ref": "#/$defs/reset"}]
    if stateful:
        defs["step"] = {"oneOf": list[Json](_steps(spec, mod, traces, max_steps, seed, quint))}
        defs["stepReply"] = _reply(json_schema(observation_type(mod)), "the state variables tagged @observe")
        requests.append({"$ref": "#/$defs/step"})
    if stateless:
        defs["case"] = _message("case", {"input": json_schema(input_type(mod))})
        defs["caseReply"] = _reply(json_schema(decide_type(mod)), "what decide returns for the input")
        requests.append({"$ref": "#/$defs/case"})
    defs["request"] = {"oneOf": requests}
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"trs adapter protocol {PROTOCOL_VERSION} for {mod.name}",
        "description": ("One JSON object per line on stdin (#/$defs/request) and stdout (the matching *Reply, "
                        "or #/$defs/errorReply). Variant tags are the spec's: an observation with another tag "
                        "is compared and reported as a mismatch, not rejected."),
        "x-trs-protocol": PROTOCOL_VERSION,
        "x-trs-module": mod.name,
        "$defs": defs,
    }
