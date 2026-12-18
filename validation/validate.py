"""Run trs on the booking project the way a user would, and write one report (ADR 0012 step 7). Not CI.

    nix run ./validation#validate -- [--mutants N] [--out FILE]
    python3 validation/validate.py --trs "python3 -m trs"   # from the trs checkout, with PYTHONPATH=src

The report is read by a person and compared across trs versions; it has no pass or fail.
"""

import argparse
import datetime
import json
import os
import random
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SPEC = Path("spec/Booking.qnt")
ADAPTER = "python3 adapter.py"

# Each bug, and what a person would expect trs to say about it.
BUGS = {
    "double-book": "another member's booking is overwritten",
    "member-cancels-any": "a member cancels another's booking",
    "viewer-reserves": "a viewer reserves",
    "admin-blocked": "an admin cannot cancel another's booking",
    "cancel-keeps": "a cancel answers 204 and keeps the booking (visible only in the table)",
    "last-cell": "room-2 pm is stored as room-2 am (visible only in the table)",
    "reuse-after-cancel": "a cancelled slot stays reserved for its old owner (needs a sequence)",
}


@dataclass(frozen=True)
class Defect:
    name: str
    old: str
    new: str
    expect: str        # the finding kind trs check should report
    verify: bool       # needs Apalache (Inv_* / Witness_*)


# Design errors put into the spec, each a copy with one change.
DEFECTS = [
    Defect("gap: an AC loses its condition",
           "| CancelFree          => i.role != Viewer and i.op == Cancel and i.slot == Free",
           "| CancelFree          => false", "gap", False),
    Defect("overlap: two ACs claim the same inputs",
           "| ReserveTaken        => i.role != Viewer and i.op == Reserve and i.slot != Free",
           "| ReserveTaken        => i.role != Viewer and i.op == Reserve", "overlap", False),
    Defect("broken rule: viewers get through",
           "| ViewerDenied        => Forbidden", "| ViewerDenied        => Booked", "rule", False),
    Defect("vacuous AC: a condition no input meets",
           "| CancelOthersAsAdmin => i.role == Admin and i.op == Cancel and i.slot == OthersTaken",
           "| CancelOthersAsAdmin => i.role == Admin and i.role == Viewer", "vacuous", False),
    Defect("unreachable witness: no user is an admin",
           "| Carol => Admin", "| Carol => Member", "witness", True),
    Defect("broken invariant: the viewer becomes a member",
           "| Dave  => Viewer", "| Dave  => Member", "invariant", True),
]


@dataclass
class Run:
    code: int
    out: str
    err: str
    seconds: float
    kinds: list[str] = field(default_factory=list)

    @property
    def findings(self) -> int:
        return len(re.findall(r"^\[[a-z]+\]", self.out, re.MULTILINE))

    @property
    def where(self) -> str:
        """Which part of conform reported mismatches: the decision table (case) and/or the flows (step)."""
        subjects = re.findall(r"^\[mismatch\] (\S+)", self.out, re.MULTILINE)
        parts = sorted({"case" if s == "case" else "step" for s in subjects})
        return " + ".join(parts) or "-"


def run(cmd: list[str], cwd: Path, env: dict[str, str] | None = None, timeout: float = 900) -> Run:
    start = time.monotonic()
    try:
        p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout,
                           env={**os.environ, **(env or {})})
        code, out, err = p.returncode, p.stdout, p.stderr
    except subprocess.TimeoutExpired:
        code, out, err = -1, "", f"timed out after {timeout}s"
    kinds = sorted(set(re.findall(r"^\[([a-z]+)\]", out, re.MULTILINE)))
    return Run(code, out, err, time.monotonic() - start, kinds)


def cell(s: str) -> str:
    return s.replace("|", "\\|").replace("\n", " ")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--trs", default="trs", help="command that runs trs (default: trs)")
    ap.add_argument("--mutate", default="mutate", help="universalmutator's mutate command")
    ap.add_argument("--mutants", default="30", help="implementation mutants to conform: a number, or all (default 30)")
    ap.add_argument("--seed", type=int, default=1, help="seed for conform and for sampling mutants (default 1)")
    ap.add_argument("--out", type=Path, default=Path("validation-report.md"), help="report file")
    args = ap.parse_args()
    trs = shlex.split(args.trs)
    lines: list[str] = []
    started = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="trs-validation-") as tmp:
        work = Path(tmp) / "booking"
        shutil.copytree(ROOT, work, ignore=shutil.ignore_patterns("reports", "__pycache__", "*.md", "flake.*"))
        for p in work.rglob("*"):
            p.chmod(p.stat().st_mode | 0o200)  # a copy out of the Nix store is read-only
        conform = [*trs, "conform", str(SPEC), "--adapter", ADAPTER, "--seed", str(args.seed)]
        version = run([*trs, "--version"], work).out.strip()
        lines += [f"# trs 検証用プロジェクトの報告 (会議室の予約、第 1 段階)", "",
                  f"- trs: {version}", f"- 日時: {datetime.datetime.now().isoformat(timespec='seconds')}",
                  f"- seed: {args.seed}", ""]

        # 1. the spec's design
        check = run([*trs, "check", str(SPEC)], work)
        matrix = run([*trs, "matrix", str(SPEC)], work)
        warnings = re.findall(r"^warning: (.*)$", matrix.out, re.MULTILINE)
        lines += ["## 1. 仕様の設計 (`trs check` / `trs matrix`)", "",
                  f"- `check`: 終了コード {check.code}、指摘 {check.findings} 件 ({check.seconds:.0f} 秒)",
                  f"- `matrix`: 終了コード {matrix.code}、警告 {len(warnings)} 件", ""]
        lines += [f"  - {w}" for w in warnings]
        if check.code != 0:
            lines += ["```", check.out.strip(), check.err.strip(), "```", ""]

        # 2. the protocol
        desc = run([*trs, "adapter", "describe", str(SPEC)], work)
        lines += ["## 2. アダプタの型 (`trs adapter describe`)", ""]
        if desc.code == 0:
            schema = json.loads(desc.out)
            steps = schema["$defs"].get("step", {}).get("oneOf", [])
            for s in steps:
                action = s["properties"]["action"]["const"]
                args_ = ", ".join(s["properties"]["args"]["properties"])
                note = s.get("description", "")
                lines.append(f"- `step` `{action}`({args_}){': ' + note if note else ''}")
            lines.append(f"- `case`: {'あり' if 'case' in schema['$defs'] else 'なし'}")
        else:
            lines += ["```", desc.err.strip(), "```"]
        lines.append("")

        # 3. the correct implementation
        clean = run(conform, work)
        lines += ["## 3. 正しい実装との照合 (`trs conform`)", "",
                  f"- 終了コード {clean.code} ({clean.seconds:.0f} 秒)"]
        lines += [f"- {c}" for c in re.findall(r"^coverage: .*$", clean.out, re.MULTILINE)]
        if clean.code != 0:
            lines += ["", "```", clean.out.strip()[-3000:], clean.err.strip()[-2000:], "```"]
        lines.append("")

        # 4. bugs put into the implementation
        lines += ["## 4. 実装に埋め込んだ不具合", "",
                  "| 不具合 | 内容 | 終了コード | 指摘 | 見つけた部分 | 秒 |", "|---|---|---|---|---|---|"]
        found = 0
        for bug, what in BUGS.items():
            r = run(conform, work, {"BOOKING_BUGS": bug})
            found += r.code == 1 and "mismatch" in r.kinds
            lines.append(f"| `{bug}` | {cell(what)} | {r.code} | {', '.join(r.kinds) or '-'} | {r.where} | "
                         f"{r.seconds:.0f} |")
        lines += ["", f"見つけた不具合: {found} / {len(BUGS)}", ""]

        # 5. design errors put into the spec
        lines += ["## 5. 仕様に埋め込んだ設計の誤り (`trs check`)", "",
                  "| 誤り | 期待する指摘 | 指摘 | 見つけたか | 秒 |", "|---|---|---|---|---|"]
        caught = 0
        original = (work / SPEC).read_text(encoding="utf-8")
        for d in DEFECTS:
            if original.count(d.old) != 1:
                lines.append(f"| {cell(d.name)} | `{d.expect}` | (仕様に `{cell(d.old)}` がない) | - | - |")
                continue
            broken = work / "spec-defect" / SPEC.name
            broken.parent.mkdir(exist_ok=True)
            broken.write_text(original.replace(d.old, d.new), encoding="utf-8")
            r = run([*trs, "check", str(broken.relative_to(work)), *([] if d.verify else ["--no-verify"])], work)
            ok = d.expect in r.kinds
            caught += ok
            lines.append(f"| {cell(d.name)} | `{d.expect}` | {', '.join(r.kinds) or '-'} (終了コード {r.code}) | "
                         f"{'yes' if ok else 'no'} | {r.seconds:.0f} |")
        lines += ["", f"見つけた誤り: {caught} / {len(DEFECTS)}", ""]

        # 6. mutants of the implementation
        server = work / "app" / "server.py"
        mutants = work / "mutants"
        mutants.mkdir()
        gen = run([*shlex.split(args.mutate), str(server), "--mutantDir", str(mutants)], work)
        pool = sorted(mutants.glob("*.py"))
        sample = pool if args.mutants == "all" else random.Random(args.seed).sample(pool, min(int(args.mutants), len(pool)))
        pristine = server.read_text(encoding="utf-8")
        by_mismatch, by_error, survivors = 0, 0, []
        mutation_start = time.monotonic()
        for m in sample:
            server.write_text(m.read_text(encoding="utf-8"), encoding="utf-8")
            r = run([*conform, "--traces", "10"], work, timeout=300)
            if r.code == 1:
                by_mismatch += 1
            elif r.code == 0:
                survivors.append(m)
            else:
                by_error += 1
        server.write_text(pristine, encoding="utf-8")
        n = len(sample)
        lines += ["## 6. 実装の変異 (universalmutator、`conform --traces 10`)", "",
                  f"- 変異体: {len(pool)} 個のうち {n} 個 (seed {args.seed}){'' if gen.code == 0 else ' (mutate: 終了コード ' + str(gen.code) + ')'}",
                  f"- 不一致で殺した: {by_mismatch}、エラー (終了コード 2 など) で殺した: {by_error}、生き残った: {len(survivors)}",
                  f"- 殺した割合: {(by_mismatch + by_error) / n:.0%}" if n else "- 殺した割合: -",
                  f"- かかった時間: {time.monotonic() - mutation_start:.0f} 秒", ""]
        for m in survivors:
            diff = run(["diff", "-u", str(server), str(m)], work).out
            body = "\n".join(l for l in diff.splitlines()[2:] if l.startswith(("-", "+")))
            lines += [f"<details><summary>生き残り: {m.name}</summary>", "", "```diff", body, "```", "", "</details>", ""]

    lines += [f"全体: {time.monotonic() - started:.0f} 秒", ""]
    args.out.write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))
    print(f"report: {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
