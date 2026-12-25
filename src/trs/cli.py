import argparse
import json
import random
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Sequence
from pathlib import Path

from trs import __version__
from trs.adapter import Adapter, AdapterError
from trs.check import Finding, dynamic_findings, replay_findings, static_findings
from trs.conform import (Unreproducible, check_trace, has_stateful, has_stateless, search_unreached, stateful_findings,
                         stateless_findings)
from trs.describe import describe
from trs.errors import QuintError
from trs.examples import example_findings, example_traces
from trs.matrix import build_matrix
from trs.quint.ir import Module, load_ir, module_of
from trs.quint.itf import generate_traces, load_steps, write_trace
from trs.sandbox import usable, wrap
from trs.mutate import mutate
from trs.scaffold import scaffold
from trs.unchecked import unchecked_findings


def _report(found: list[Finding], noun: str) -> int:
    for f in found:
        print(f.line())
    print(f"{len(found)} {noun}")
    return 1 if found else 0


def _adapter_cmd(args: argparse.Namespace, hide_dirs: Sequence[Path] = (), hide_files: Sequence[Path] = ()) -> list[str]:
    cmd = shlex.split(args.adapter)
    if not cmd:
        raise AdapterError("empty adapter command")
    if args.no_sandbox:
        print("sandbox: off (--no-sandbox)")
        return cmd
    if not sys.platform.startswith("linux"):
        print("sandbox: off (bubblewrap is Linux-only)")
        return cmd
    bwrap = shutil.which("bwrap")
    if bwrap is None:
        raise AdapterError("bubblewrap (bwrap) not found: install it, or pass --no-sandbox to run the adapter unguarded")
    if not usable(bwrap):
        raise AdapterError("bubblewrap cannot create its namespaces here: see README (サンドボックス), or pass --no-sandbox")
    if shutil.which(cmd[0]) is None:  # under bwrap a missing program is only an opaque exit 1
        raise AdapterError(f"cannot start adapter {cmd!r}: {cmd[0]!r} not found or not executable")
    print("sandbox: bubblewrap")
    return wrap(bwrap, cmd, args.spec, hide_dirs, hide_files)


def _conform(args: argparse.Namespace, mod: Module) -> int:
    if not (has_stateless(mod) or has_stateful(mod)):
        raise QuintError("nothing to conform: define decide and ALL_INPUTS, or tag state variables with @observe")
    seed = args.seed if args.seed is not None else random.randrange(2**31)
    print(f"seed: {seed}")
    if args.record:
        record, cwd = args.record.resolve(), Path.cwd().resolve()
        if cwd == record or record in cwd.parents:
            raise ValueError("--record must not contain the working directory (the sandbox hides it from the adapter)")
        args.record.mkdir(parents=True, exist_ok=True)  # must exist before the sandbox hides it
    found: list[Finding] = []
    with tempfile.TemporaryDirectory(prefix="trs-") as tmp:
        hide = [Path(tmp), *([args.record] if args.record else [])]
        with Adapter(_adapter_cmd(args, hide), args.adapter_timeout) as adapter:
            if has_stateless(mod):
                found += stateless_findings(args.spec, mod, adapter)
            else:
                print("stateless: skipped (no decide / ALL_INPUTS)")
            if has_stateful(mod):
                traces = generate_traces(args.spec, mod.name, args.traces, args.max_steps, seed, Path(tmp))
                named = example_traces(args.spec, mod, traces)
                if named:
                    print(f"examples: {', '.join(n for n, _ in named)} (compared after the generated traces)")
                result = stateful_findings(args.spec, mod, adapter, traces, named=named)
                for w, hits in sorted(result.reached.items()):
                    print(f"coverage: {w} {hits}/{result.checked} traces")
                unreached = [w for w, hits in sorted(result.reached.items()) if hits == 0]
                search_unreached(args.spec, mod, adapter, result, args.search_samples, args.max_steps, seed,
                                 Path(tmp) / "search")
                for w in unreached if args.search_samples > 0 else []:
                    if w in result.found:
                        n = len(load_steps(result.found[w]))
                        print(f"search: {w} reached by a {n}-step trace, compared as {result.found[w].name}")
                    elif w in result.uncompared:
                        print(f"search: {w} found {result.uncompared[w].name}, which did not count")
                    elif result.reached[w]:
                        print(f"search: {w} reached by a trace searched for another witness")
                    else:
                        print(f"search: {w} not reached in {args.search_samples} model samples")
                found += result.unstable + result.unexercised()
                for n, cx in enumerate(result.counterexamples, 1):
                    found.append(cx.finding())
                    if args.record:
                        path = write_trace(args.record / f"mismatch-{n}.itf.json", cx.steps, cx.model, cx.observed,
                                           args.spec.name, f"trs counterexample (seed {seed}, {cx.trace})")
                        print(f"recorded: {path}")
            else:
                print("stateful: skipped (no state variable tagged @observe)")
    return _report(found, "finding(s)")


def _mutate(args: argparse.Namespace, mod: Module) -> int:
    r = mutate(args.spec, mod, args.jobs, args.verify, args.max_steps)
    print(f"mutants: {r.mutants}" + (f" ({len(r.invalid)} not valid Quint, skipped)" if r.invalid else ""))
    kinds: dict[str, int] = {}
    for _, ks in r.killed:
        for k in ks:
            kinds[k] = kinds.get(k, 0) + 1
    print(f"killed: {len(r.killed)}" + (f" (by {', '.join(f'{k} {n}' for k, n in sorted(kinds.items()))})"
                                        if kinds else ""))
    for m, why in r.stopped:
        print(f"  [stopped] line {m.line} {m.what}: the check failed on it ({why})")
    checks = "static checks and examples" + (", Inv_* and Witness_*" if args.verify else "")
    print(f"survived: {len(r.survived)} (no {checks} noticed)")
    for m in r.survived:
        print(f"  [survivor] line {m.line} {m.what}")
    return 0


def _init(args: argparse.Namespace, mod: Module) -> int:
    to_stdout = str(args.output) == "-"
    if not to_stdout and args.output.exists() and not args.force:
        raise FileExistsError(f"{args.output} exists: the scaffold is written once (pass --force to overwrite it)")
    text = scaffold(args.spec, mod, args.traces, args.max_steps, args.seed)
    if to_stdout:
        sys.stdout.write(text)
        return 0
    args.output.write_text(text, encoding="utf-8")
    print(f"wrote {args.output}: fill in the TODOs from the top, then run `ty check {args.output}`", file=sys.stderr)
    return 0


def _replay(args: argparse.Namespace, mod: Module) -> int:
    steps = load_steps(args.trace)  # before bwrap: it creates a missing bind target on the real filesystem
    siblings = sorted(args.trace.resolve().parent.glob("*.itf.json"))  # records hold model states
    found: list[Finding] = []
    with Adapter(_adapter_cmd(args, hide_files=[args.trace, *siblings]), args.adapter_timeout) as adapter:
        try:
            cx = check_trace(args.spec, mod, adapter, args.trace.name, steps)
            found = [cx.finding()] if cx else []
        except Unreproducible:
            found = [Finding("nondeterministic", args.trace.name, "the mismatch did not reproduce while shrinking")]
    return _report(found, "mismatch(es)")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="trs")
    parser.add_argument("--version", action="version", version=f"trs {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    check = sub.add_parser("check", help="find gaps, overlaps, vacuous ACs, broken rules, invariants and witnesses")
    check.add_argument("spec", type=Path)
    check.add_argument("--main", help="module name (default: file stem)")
    check.add_argument("--max-steps", type=int, default=10)
    check.add_argument("--no-verify", action="store_true", help="skip Apalache (invariants and witnesses)")

    matrix = sub.add_parser("matrix", help="print the design matrix and its warnings")
    matrix.add_argument("spec", type=Path)
    matrix.add_argument("--main", help="module name (default: file stem)")
    matrix.add_argument("--max-refs", type=int, default=4)

    conform = sub.add_parser("conform", help="compare an adapter with the spec: every input, then generated traces")
    conform.add_argument("spec", type=Path)
    conform.add_argument("--adapter", required=True, help="command that starts the adapter (split like a shell)")
    conform.add_argument("--main", help="module name (default: file stem)")
    conform.add_argument("--traces", type=int, default=20, help="number of generated traces")
    conform.add_argument("--max-steps", type=int, default=10, help="maximum steps per trace")
    conform.add_argument("--seed", type=int, help="seed for trace generation (default: random, printed)")
    conform.add_argument("--search-samples", type=int, default=10000,
                         help="model runs per Witness_* no trace reached, searching for one that does (0: no search)")
    conform.add_argument("--record", type=Path, help="directory for shrunk counterexamples (ITF)")
    conform.add_argument("--adapter-timeout", type=float, default=10.0,
                         help="seconds to wait for each adapter reply (default 10)")
    conform.add_argument("--no-sandbox", action="store_true",
                         help="run the adapter without bubblewrap (it can then read the spec and records)")

    replay = sub.add_parser("replay", help="replay one ITF trace on the adapter (shrinks a mismatch)")
    replay.add_argument("spec", type=Path)
    replay.add_argument("trace", type=Path)
    replay.add_argument("--adapter", required=True, help="command that starts the adapter (split like a shell)")
    replay.add_argument("--main", help="module name (default: file stem)")
    replay.add_argument("--adapter-timeout", type=float, default=10.0,
                         help="seconds to wait for each adapter reply (default 10)")
    replay.add_argument("--no-sandbox", action="store_true",
                        help="run the adapter without bubblewrap (it can then read the spec and records)")

    mut = sub.add_parser("mutate", help="report the parts of the spec no check pins down (a report: exits 0)")
    mut.add_argument("spec", type=Path)
    mut.add_argument("--main", help="module name (default: file stem)")
    mut.add_argument("--jobs", type=int, default=4, help="mutants checked at once (default 4)")
    mut.add_argument("--verify", action="store_true",
                     help="check the survivors with Inv_* and Witness_* too (Apalache; slow)")
    mut.add_argument("--max-steps", type=int, default=10, help="with --verify: Apalache's maximum steps")

    adapter = sub.add_parser("adapter", help="help writing an adapter for a spec")
    adapter_sub = adapter.add_subparsers(dest="adapter_cmd", required=True)
    desc = adapter_sub.add_parser("describe", help="print the spec's adapter protocol as JSON Schema")
    desc.add_argument("spec", type=Path)
    desc.add_argument("--main", help="module name (default: file stem)")
    desc.add_argument("--traces", type=int, default=20, help="generated traces to collect step actions from")
    desc.add_argument("--max-steps", type=int, default=10, help="maximum steps per trace")
    desc.add_argument("--seed", type=int, default=0, help="seed for trace generation (default 0: the same output)")
    init = adapter_sub.add_parser("init", help="write a typed adapter scaffold for the spec (once: then it is yours)")
    init.add_argument("spec", type=Path)
    init.add_argument("--main", help="module name (default: file stem)")
    init.add_argument("--lang", choices=["python"], default="python", help="language of the scaffold (python)")
    init.add_argument("-o", "--output", type=Path, default=Path("adapter.py"),
                      help="file to write (default adapter.py; - for stdout)")
    init.add_argument("--force", action="store_true", help="overwrite the output file if it exists")
    init.add_argument("--traces", type=int, default=20, help="generated traces to collect step actions from")
    init.add_argument("--max-steps", type=int, default=10, help="maximum steps per trace")
    init.add_argument("--seed", type=int, default=0, help="seed for trace generation (default 0: the same output)")

    args = parser.parse_args(argv)
    try:
        if not args.spec.is_file():
            raise FileNotFoundError(f"no such spec: {args.spec}")
        mod = module_of(load_ir(args.spec), args.main or args.spec.stem)
        if args.cmd == "matrix":
            print(build_matrix(mod, max_refs=args.max_refs).render())
            return 0
        if args.cmd == "conform":
            return _conform(args, mod)
        if args.cmd == "replay":
            return _replay(args, mod)
        if args.cmd == "mutate":
            return _mutate(args, mod)
        if args.cmd == "adapter" and args.adapter_cmd == "init":
            return _init(args, mod)
        if args.cmd == "adapter":
            schema = describe(args.spec, mod, args.traces, args.max_steps, args.seed)
            print(json.dumps(schema, ensure_ascii=False, indent=2))
            return 0
        found = (static_findings(args.spec, mod) + replay_findings(args.spec, mod, max_steps=args.max_steps)
                 + example_findings(args.spec, mod) + unchecked_findings(mod))
        if not args.no_verify:
            found += dynamic_findings(args.spec, mod, max_steps=args.max_steps)
        return _report(found, "finding(s)")
    except (QuintError, AdapterError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as e:
        print(f"trs: {e}", file=sys.stderr)
        return 2
