"""Start the adapter where the oracle is out of reach (ADR 0005): bubblewrap, Linux only.

This guards against an adapter that reads expected values at run time. It is not a security
boundary: an adapter written with the spec in view can still hard-code it, which mutation
testing of the implementation catches instead.
"""

import os
import subprocess
from pathlib import Path

ORACLE_GLOBS = ("*.qnt", "*.itf.json")


def usable(bwrap: str) -> bool:
    """Whether bubblewrap can create its namespaces here (not in the Nix build sandbox, for one)."""
    try:
        return subprocess.run([bwrap, "--dev-bind", "/", "/", "true"], capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def wrap(bwrap: str, cmd: list[str], spec: Path, hide_dirs=(), hide_files=()) -> list[str]:
    root = spec.resolve().parent
    files = {p.resolve() for g in ORACLE_GLOBS for p in root.rglob(g) if p.is_file()}
    files |= {spec.resolve(), *(Path(f).resolve() for f in hide_files)}
    argv = [bwrap, "--dev-bind", "/", "/", "--unshare-pid", "--proc", "/proc", "--die-with-parent"]
    for f in sorted(files):  # --dev-bind: --ro-bind sets nodev, which makes /dev/null unopenable
        argv += ["--dev-bind", "/dev/null", str(f)]
    for d in hide_dirs:
        argv += ["--tmpfs", str(Path(d).resolve())]
    return argv + ["--chdir", os.getcwd(), "--", *cmd]
