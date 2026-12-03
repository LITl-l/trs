import argparse
import subprocess
import sys
from pathlib import Path

from trs import __version__
from trs.check import dynamic_findings, static_findings
from trs.errors import QuintError
from trs.matrix import build_matrix
from trs.quint.ir import load_ir, module_of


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

    args = parser.parse_args(argv)
    try:
        if not args.spec.is_file():
            raise FileNotFoundError(f"no such spec: {args.spec}")
        mod = module_of(load_ir(args.spec), args.main or args.spec.stem)
        if args.cmd == "matrix":
            print(build_matrix(mod, max_refs=args.max_refs).render())
            return 0
        found = static_findings(args.spec, mod)
        if not args.no_verify:
            found += dynamic_findings(args.spec, mod, max_steps=args.max_steps)
        for f in found:
            print(f.line())
        print(f"{len(found)} finding(s)")
        return 1 if found else 0
    except (QuintError, OSError, ValueError, KeyError, subprocess.TimeoutExpired) as e:
        print(f"trs: {e}", file=sys.stderr)
        return 2
