"""Evaluate Quint expressions with one REPL process per batch."""

import subprocess
import tempfile
from pathlib import Path

from trs.errors import QuintError

_SENTINEL = '"<<trs:{}>>"'
_ERROR_MARKERS = ("static analysis error", "runtime error", "Error [QNT")


def evaluate(spec: Path, module: str, exprs: list[str], quint: str = "quint", timeout: float = 300) -> list[str]:
    # A sentinel string after each expression delimits multi-line results.
    script = "".join(f"{expr}\n{_SENTINEL.format(n)}\n" for n, expr in enumerate(exprs))
    # quint cuts piped stdout at 64 KiB when it exits, so the REPL writes to a file.
    with tempfile.TemporaryFile("w+", encoding="utf-8") as out:
        proc = subprocess.run(
            # The Rust REPL backend dies on piped stdin (quint 0.33.1); the TypeScript one does not.
            [quint, "-q", "--backend", "typescript", "-r", f"{spec}::{module}"],
            input=script, stdout=out, stderr=subprocess.PIPE, text=True, timeout=timeout,
        )
        out.seek(0)
        stdout = out.read()
    results: list[str] = []
    buf: list[str] = []
    for line in stdout.splitlines():
        if len(results) < len(exprs) and line == _SENTINEL.format(len(results)):
            text = "\n".join(buf).strip()
            expr = exprs[len(results)]
            if not text or any(m in text for m in _ERROR_MARKERS):
                raise QuintError(f"quint could not evaluate {expr!r}: {text or proc.stderr.strip()}")
            results.append(text)
            buf = []
        else:
            buf.append(line)
    if len(results) != len(exprs):
        raise QuintError(
            f"quint REPL stopped after {len(results)}/{len(exprs)} expressions "
            f"(exit {proc.returncode}): {proc.stderr.strip() or stdout[-500:]}"
        )
    return results
