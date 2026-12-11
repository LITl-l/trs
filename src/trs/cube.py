"""Summarise a set of uncovered inputs as wildcard cubes, without SMT (ADR 0003)."""

from collections import defaultdict

WILDCARD = "*"

type Row = tuple[tuple[str, str], ...]


def compress(rows: list[dict[str, str]], domains: dict[str, set[str]]) -> list[dict[str, str]]:
    current = {tuple(sorted(r.items())) for r in rows}
    while True:
        nxt = current
        for f in sorted(domains):
            groups: dict[Row, set[str]] = defaultdict(set)
            for row in nxt:
                rest = tuple(kv for kv in row if kv[0] != f)
                groups[rest].add(dict(row)[f])
            merged: set[Row] = set()
            for rest, vals in groups.items():
                if WILDCARD in vals or vals >= domains[f]:
                    merged.add(tuple(sorted(rest + ((f, WILDCARD),))))
                else:
                    merged.update(tuple(sorted(rest + ((f, v),))) for v in vals)
            nxt = merged
        if nxt == current:
            return [dict(r) for r in sorted(current)]
        current = nxt
